"""World/entity model (Phase 1.3): map-aware movement, collision,
staircase auto-climb, gravity/falling, jump, and a per-tick movement
budget as a server-side speed sanity check (README §10 anti-cheat).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum

from iron_front.common.mapformat import MapData, Staircase
from iron_front.common.tuning import SPRINT_SPEED_MULTIPLIER

MAX_MOVE_PER_TICK = 2.0
"""World units. Bounds how far a single entity may move between tick
resets, regardless of how many move intents a client sends -- catches
speed-hacking without needing per-intent rate limiting."""

SPRINT_MAX_MOVE_PER_TICK = MAX_MOVE_PER_TICK * SPRINT_SPEED_MULTIPLIER
"""Same idea, raised for intents that declare sprint=True -- shares the
client's speed multiplier (common/tuning.py) so the server never rejects
a legitimately-sprinting client's own movement as speed-hacking."""

MAX_STEP_UP = 1.5
"""Height difference (world units) a horizontal move may climb instantly
(a curb/step), vs. requiring a staircase or turning into a fall."""

FOOTSTEP_STEP_DISTANCE = 0.5
"""World units between footstep sound events (~a stride length, map
units ~= metres). Without this, a footstep event fires on every
successful move tick (20/s) regardless of how little ground was actually
covered -- audibly a machine-gun rattle rather than footsteps, reported
live during testing (session 2026-08-19). Scaled up from 0.9 to 2.2
alongside the base move speed increase to ~6 m/s (client/ui/input_loop.py,
2026-08-23) for a realistic ~2.7 steps/sec jog cadence -- then back down
to 0.5 (2026-09-12) after live feedback that a single brief tap of the
move key (one MOVE_STEP_SIZE=0.3 intent, or a couple in quick succession)
crossed neither 2.2 nor 0.9, so a lone tap played no sound at all --
silence read as "my input didn't register," worse for a screen-reader-
first game than a faster continuous-walk cadence (~12 steps/sec) reads as
unrealistic. Deliberate trade of jog realism for tap responsiveness; may
need another live-tuning pass."""

GRAVITY = 20.0
JUMP_VELOCITY = 6.0


class EntityState(StrEnum):
    ALIVE = "alive"
    DEAD = "dead"


@dataclass
class Entity:
    entity_id: int
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    facing: float = 0.0
    pitch: float = 0.0
    hp: float = 100.0
    state: EntityState = EntityState.ALIVE
    player_id: str | None = None
    username: str | None = None
    vz: float = 0.0
    airborne: bool = False
    moved_this_tick: float = field(default=0.0, repr=False)
    respawn_at: float | None = field(default=None, repr=False)
    """time.monotonic() timestamp when a dead entity should auto-respawn."""
    distance_since_footstep: float = field(default=0.0, repr=False)
    stunned_until: float | None = field(default=None, repr=False)
    """time.monotonic() timestamp until which this entity can't act. A
    flash-stun in an audio game can't be a screen-white -- it's a
    disorientation the player has to hear and wait out."""
    vehicle_id: int | None = None
    seat: str | None = None
    """Set together (Phase 2.4): while both are set, server/main.py
    redirects this entity's move/turn/fire intents to its vehicle instead
    of resolving them as a walking/shooting player, and its x/y/z are
    kept slaved to the vehicle's position every tick."""

    def is_stunned(self, now: float) -> bool:
        return self.stunned_until is not None and now < self.stunned_until

    def to_state(self) -> dict:
        return {
            "id": self.entity_id,
            "x": self.x,
            "y": self.y,
            "z": self.z,
            "facing": self.facing,
            "hp": self.hp,
            "state": self.state.value,
        }


@dataclass
class MoveResult:
    moved: bool
    blocked: bool = False
    rate_limited: bool = False
    tiletype: str | None = None
    footstep: bool = False
    """True only once accumulated distance since the last footstep event
    crosses FOOTSTEP_STEP_DISTANCE -- not every successful move."""


def _staircase_height(staircase: Staircase, x: float, y: float) -> float:
    b = staircase.bounds
    if staircase.axis == "x":
        span = b.maxx - b.minx
        t = 0.0 if span == 0 else (x - b.minx) / span
    else:
        span = b.maxy - b.miny
        t = 0.0 if span == 0 else (y - b.miny) / span
    if staircase.reverse:
        t = 1.0 - t
    t = max(0.0, min(1.0, t))
    return b.minz + t * (b.maxz - b.minz)


@dataclass
class World:
    map_data: MapData
    entities: dict[int, Entity] = field(default_factory=dict)
    _next_id: int = 1
    _next_spawn_index: int = 0

    def spawn(self, player_id: str | None = None, username: str | None = None) -> Entity:
        x, y, z = self.next_spawn_point()
        entity = Entity(
            entity_id=self._next_id, x=x, y=y, z=z, player_id=player_id, username=username
        )
        self.entities[entity.entity_id] = entity
        self._next_id += 1
        return entity

    def next_spawn_point(self) -> tuple[float, float, float]:
        if not self.map_data.spawns:
            return (0.0, 0.0, 0.0)
        spawn = self.map_data.spawns[self._next_spawn_index % len(self.map_data.spawns)]
        self._next_spawn_index += 1
        return (spawn.x, spawn.y, spawn.z)

    def despawn(self, entity_id: int) -> None:
        self.entities.pop(entity_id, None)

    def ground_height(self, x: float, y: float) -> float | None:
        staircase = next(
            (s for s in self.map_data.staircases if s.bounds.contains_xy(x, y)), None
        )
        if staircase is not None:
            return _staircase_height(staircase, x, y)
        platform = self.map_data.platform_at(x, y)
        if platform is None or platform.is_wall:
            return None
        return platform.bounds.maxz

    def reset_tick_budgets(self) -> None:
        for entity in self.entities.values():
            entity.moved_this_tick = 0.0

    def apply_move(
        self,
        entity_id: int,
        dx: float,
        dy: float,
        sprint: bool = False,
        sprint_budget_multiplier: float = 1.0,
    ) -> MoveResult:
        """`sprint_budget_multiplier` (Phase 4.4) widens only the sprint
        budget -- skills make you run faster, not cheat the walk cap."""
        entity = self.entities.get(entity_id)
        if entity is None or entity.state is not EntityState.ALIVE:
            return MoveResult(moved=False)

        step = math.hypot(dx, dy)
        budget = SPRINT_MAX_MOVE_PER_TICK if sprint else MAX_MOVE_PER_TICK
        if sprint:
            budget *= sprint_budget_multiplier
        if entity.moved_this_tick + step > budget:
            return MoveResult(moved=False, rate_limited=True)

        new_x, new_y = entity.x + dx, entity.y + dy
        target_z = self.ground_height(new_x, new_y)
        if target_z is None:
            return MoveResult(moved=False, blocked=True)

        drop = entity.z - target_z
        if drop > MAX_STEP_UP:
            # Stepped off a ledge -- start falling rather than snapping down
            # or blocking; gravity_tick() carries it the rest of the way.
            entity.x, entity.y = new_x, new_y
            entity.airborne = True
            entity.moved_this_tick += step
            tiletype = None
        elif target_z - entity.z > MAX_STEP_UP:
            return MoveResult(moved=False, blocked=True)
        else:
            entity.x, entity.y, entity.z = new_x, new_y, target_z
            entity.moved_this_tick += step
            platform = self.map_data.platform_at(new_x, new_y)
            tiletype = platform.tiletype if platform else None

            entity.distance_since_footstep += step
            if entity.distance_since_footstep >= FOOTSTEP_STEP_DISTANCE:
                entity.distance_since_footstep -= FOOTSTEP_STEP_DISTANCE
                return MoveResult(moved=True, tiletype=tiletype, footstep=True)
            return MoveResult(moved=True, tiletype=tiletype)

        return MoveResult(moved=True, tiletype=tiletype)

    def start_jump(self, entity_id: int) -> bool:
        entity = self.entities.get(entity_id)
        if entity is None or entity.state is not EntityState.ALIVE or entity.airborne:
            return False
        entity.vz = JUMP_VELOCITY
        entity.airborne = True
        return True

    def gravity_tick(self, dt: float) -> None:
        for entity in self.entities.values():
            if not entity.airborne:
                continue
            entity.z += entity.vz * dt
            entity.vz -= GRAVITY * dt
            ground = self.ground_height(entity.x, entity.y)
            floor = ground if ground is not None else 0.0
            if entity.z <= floor:
                entity.z = floor
                entity.vz = 0.0
                entity.airborne = False

    def snapshot(self) -> list[dict]:
        return [e.to_state() for e in self.entities.values()]
