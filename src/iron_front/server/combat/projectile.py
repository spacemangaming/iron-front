"""In-flight projectiles and explosives (Phase 2.2).

Unlike hitscan (Phase 1.5), these exist in the world for a while: they
travel, can be heard travelling, and resolve later -- on impact, at the
end of their range, or on a fuse. That "can be heard travelling" is the
reason they're simulated server-side rather than faked on the client:
the incoming-rocket cue is often the only warning a player gets, so its
position has to be authoritative and identical for everyone.

Donors: ZHA's grenade.py/timebomb.py (fuse + travel + blast shape) and
CoD's explosives.py, both rewritten from hardcoded per-entity constants
to config-driven parameters.
"""
from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from iron_front.common.mapformat import MapData
from iron_front.common.rotation import (
    calculate_theta,
    calculate_x_y_angle,
    get_3d_distance,
    turn_toward,
)
from iron_front.server.combat.weapon import WeaponConfig, find_nearest_in_cone
from iron_front.server.entity import Entity, EntityState

DIRECT_HIT_RADIUS = 1.0
"""World units. A projectile passing this close to an entity counts as a
direct hit -- entities are points in this sim, so a moving projectile
needs some body width to connect with."""

MAX_STEP_DISTANCE = 1.0
"""World units per substep. A fast projectile crossing several units in
one tick would otherwise step straight through a wall or a player."""


@dataclass
class Projectile:
    """One in-flight round. `config` carries the stats; the projectile
    only tracks where it is and how far it has left to go."""

    projectile_id: int
    owner_id: int
    config: WeaponConfig
    x: float
    y: float
    z: float
    facing: float
    pitch: float = 0.0
    speed: float = 20.0
    """World units per second."""
    range_remaining: float = 0.0
    explosive: bool = False
    blast_radius: float = 0.0
    fuse_remaining: float | None = None
    """Seconds until detonation regardless of impact (None = no fuse:
    detonates/expires on impact or at end of range)."""
    min_damage: float = 0.0
    max_damage: float = 0.0
    stun_time: float = 0.0
    """Milliseconds of disorientation this inflicts on detonation."""
    stopped: bool = False
    """A fused projectile that has landed but not yet gone off -- a
    grenade on the ground still ticking."""
    landed_this_step: bool = False
    """Set for the one step on which it came to rest, so the server can
    emit the landing sound. A grenade you can hear land is a grenade you
    can still run from."""
    guided: bool = False
    turn_rate: float = 0.0
    """Degrees/second this may correct its heading toward locked_target_id."""
    locked_target_id: int | None = None
    """Set once, at launch, from a search identical to hitscan's
    targeting (find_nearest_in_cone) -- never re-acquired if lost, so
    breaking line of sight or outrunning it is real counterplay."""
    lock_search_done: bool = False
    """The lock search happens on the first step (not at spawn -- spawn
    doesn't see the entity list), exactly once regardless of outcome."""

    def state(self) -> dict:
        return {
            "id": self.projectile_id,
            "owner_id": self.owner_id,
            "weapon_id": self.config.weapon_id,
            "x": self.x,
            "y": self.y,
            "z": self.z,
            "explosive": self.explosive,
            "stopped": self.stopped,
        }


@dataclass
class ProjectileOutcome:
    """What a projectile did when it resolved."""

    projectile: Projectile
    kind: str  # "direct_hit" | "detonated" | "expired"
    hits: list[tuple[Entity, float]] = field(default_factory=list)
    stunned: list[Entity] = field(default_factory=list)
    """Everyone caught in a stun blast. Separate from `hits` because a
    stun lands on people it does no damage to."""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


def projectile_from_config(
    projectile_id: int,
    shooter: Entity,
    config: WeaponConfig,
    *,
    thrown: bool = False,
) -> Projectile:
    """Spawn a projectile at the shooter, parameterized by the weapon
    config (or by its `thrown` stats when it's being thrown)."""
    stats = config.thrown if thrown and config.thrown else None
    weapon_range = stats.get("range", config.range) if stats else config.range
    min_damage = stats.get("min_damage", config.min_damage) if stats else config.min_damage
    max_damage = stats.get("max_damage", config.max_damage) if stats else config.max_damage
    speed = config.projectile_speed or _speed_from_speedtime(stats) or 20.0

    fuse = None if config.fuse_time is None else config.fuse_time / 1000.0
    return Projectile(
        projectile_id=projectile_id,
        owner_id=shooter.entity_id,
        config=config,
        x=shooter.x,
        y=shooter.y,
        z=shooter.z,
        facing=shooter.facing,
        pitch=shooter.pitch,
        speed=speed,
        range_remaining=weapon_range,
        explosive=config.blast_radius is not None,
        blast_radius=config.blast_radius or 0.0,
        fuse_remaining=fuse,
        min_damage=min_damage,
        max_damage=max_damage,
        stun_time=config.stun_time or 0.0,
        guided=config.guided,
        turn_rate=config.turn_rate or 0.0,
    )


def _speed_from_speedtime(stats: dict | None) -> float | None:
    """ZHA expresses throw speed as `speedtime`: milliseconds per one-unit
    step. Convert to units/second so both schemas drive the same sim."""
    if not stats:
        return None
    speedtime = stats.get("speedtime")
    if not speedtime:
        return None
    return 1000.0 / speedtime


def step_projectile(
    projectile: Projectile,
    entities: list[Entity],
    map_data: MapData,
    dt: float,
) -> ProjectileOutcome | None:
    """Advance one projectile by `dt` seconds. Returns an outcome when it
    resolves this step, or None while it's still in flight."""
    projectile.landed_this_step = False
    if projectile.fuse_remaining is not None:
        projectile.fuse_remaining -= dt
        if projectile.fuse_remaining <= 0:
            return _detonate(projectile, entities, map_data)

    if projectile.stopped:
        return None

    if projectile.guided:
        _update_guidance(projectile, entities, map_data, dt)

    remaining = projectile.speed * dt
    while remaining > 0:
        step = min(MAX_STEP_DISTANCE, remaining, projectile.range_remaining)
        if step <= 0:
            break
        remaining -= step
        projectile.range_remaining -= step

        # rotation.move() steps exactly one unit; a projectile needs a
        # scaled step, so take the same compass math directly.
        theta = calculate_theta(projectile.facing)
        projectile.x += math.sin(theta) * step
        projectile.y += math.cos(theta) * step

        if map_data.is_blocked(projectile.x, projectile.y, projectile.z):
            return _on_impact(projectile, entities, map_data)

        target = _entity_at(projectile, entities)
        if target is not None:
            return _on_impact(projectile, entities, map_data, direct_target=target)

        if projectile.range_remaining <= 0:
            return _on_impact(projectile, entities, map_data)

    return None


def _update_guidance(
    projectile: Projectile, entities: list[Entity], map_data: MapData, dt: float
) -> None:
    """A guided projectile locks on once, on its first step (using the
    same range/spread cone search hitscan targeting uses, from wherever
    the projectile currently is -- on step one that's still the launch
    point/heading), then corrects its heading toward that target's
    current position each step, limited by turn_rate*dt. Losing the
    target (dies, or was never found) just leaves it flying straight."""
    if not projectile.lock_search_done:
        projectile.lock_search_done = True
        candidates = [e for e in entities if e.entity_id != projectile.owner_id]
        target = find_nearest_in_cone(
            projectile, candidates, projectile.range_remaining, projectile.config.spread, map_data
        )
        if target is not None:
            projectile.locked_target_id = target.entity_id

    if projectile.locked_target_id is None:
        return
    target = next(
        (
            e
            for e in entities
            if e.entity_id == projectile.locked_target_id and e.state is EntityState.ALIVE
        ),
        None,
    )
    if target is None:
        projectile.locked_target_id = None
        return
    bearing = calculate_x_y_angle(projectile.x, projectile.y, target.x, target.y, 0.0)
    projectile.facing = turn_toward(projectile.facing, bearing, projectile.turn_rate * dt)


def _entity_at(projectile: Projectile, entities: list[Entity]) -> Entity | None:
    for entity in entities:
        if entity.entity_id == projectile.owner_id or entity.state is not EntityState.ALIVE:
            continue
        distance = get_3d_distance(
            projectile.x, projectile.y, projectile.z, entity.x, entity.y, entity.z
        )
        if distance <= DIRECT_HIT_RADIUS:
            return entity
    return None


def _on_impact(
    projectile: Projectile,
    entities: list[Entity],
    map_data: MapData,
    direct_target: Entity | None = None,
) -> ProjectileOutcome | None:
    if projectile.explosive:
        if projectile.fuse_remaining is not None:
            # A fused explosive that lands keeps ticking where it fell --
            # this is what makes a grenade "cookable" and audible on the
            # ground before it goes off.
            if not projectile.stopped:
                projectile.landed_this_step = True
            projectile.stopped = True
            return None
        return _detonate(projectile, entities, map_data)

    if direct_target is not None:
        damage = (projectile.min_damage + projectile.max_damage) / 2
        return ProjectileOutcome(
            projectile=projectile,
            kind="direct_hit",
            hits=[(direct_target, damage)],
            x=projectile.x,
            y=projectile.y,
            z=projectile.z,
        )
    return ProjectileOutcome(
        projectile=projectile,
        kind="expired",
        x=projectile.x,
        y=projectile.y,
        z=projectile.z,
    )


def _detonate(
    projectile: Projectile,
    entities: list[Entity],
    map_data: MapData,
    cover: Sequence[object] = (),
) -> ProjectileOutcome:
    from iron_front.server.combat.damage import entities_in_blast

    hits = entities_in_blast(
        entities,
        projectile.x,
        projectile.y,
        projectile.z,
        projectile.blast_radius,
        projectile.min_damage,
        projectile.max_damage,
        map_data,
        cover,
    )
    stunned: list[Entity] = []
    if projectile.stun_time > 0:
        # A stun ignores the damage falloff -- being at the edge of a
        # flash still disorients you, and it lands on people the blast
        # does no damage to at all.
        stunned = [
            entity
            for entity in entities
            if entity.state is EntityState.ALIVE
            and get_3d_distance(
                projectile.x, projectile.y, projectile.z, entity.x, entity.y, entity.z
            )
            <= projectile.blast_radius
            and (
                map_data is None
                or blast_reaches_entity(map_data, projectile, entity, cover)
            )
        ]

    return ProjectileOutcome(
        projectile=projectile,
        kind="detonated",
        hits=hits,
        stunned=stunned,
        x=projectile.x,
        y=projectile.y,
        z=projectile.z,
    )


def blast_reaches_entity(
    map_data: MapData, projectile: Projectile, entity: Entity, cover: Sequence[object] = ()
) -> bool:
    from iron_front.server.combat.damage import blast_reaches

    return blast_reaches(map_data, projectile.x, projectile.y, projectile.z, entity, cover)


@dataclass
class ProjectileSim:
    """Owns every in-flight projectile for one world."""

    _next_id: int = 1
    projectiles: dict[int, Projectile] = field(default_factory=dict)

    def spawn(self, shooter: Entity, config: WeaponConfig, *, thrown: bool = False) -> Projectile:
        projectile = projectile_from_config(self._next_id, shooter, config, thrown=thrown)
        self.projectiles[projectile.projectile_id] = projectile
        self._next_id += 1
        return projectile

    def step(
        self, entities: list[Entity], map_data: MapData, dt: float
    ) -> list[ProjectileOutcome]:
        outcomes: list[ProjectileOutcome] = []
        for projectile_id, projectile in list(self.projectiles.items()):
            outcome = step_projectile(projectile, entities, map_data, dt)
            if outcome is not None:
                outcomes.append(outcome)
                del self.projectiles[projectile_id]
        return outcomes

    def states(self) -> list[dict]:
        return [p.state() for p in self.projectiles.values()]


@dataclass
class Deployable:
    """Something a player placed in the world.

    Three kinds, per config (`deployable_kind`): a "mine" arms after a
    delay and detonates on proximity; "cover" is inert geometry that
    blocks shots; "resupply" refills ammo when someone interacts with it.
    Only mines tick -- the other two just sit there being useful.
    """

    deployable_id: int
    owner_id: int
    config: WeaponConfig
    x: float
    y: float
    z: float
    armed_at: float
    """time.monotonic() timestamp when this becomes live."""
    trigger_radius: float = 3.0
    blast_radius: float = 6.0
    min_damage: float = 0.0
    max_damage: float = 0.0
    expires_at: float | None = None
    kind: str = "mine"
    cover_radius: float = 0.0
    uses_remaining: int = 1
    """Resupply crates are consumable; a crate with unlimited uses would
    make ammo management meaningless."""

    @property
    def is_mine(self) -> bool:
        return self.kind == "mine"

    @property
    def blocks_line_of_sight(self) -> bool:
        return self.kind == "cover" and self.cover_radius > 0

    def is_armed(self, now: float) -> bool:
        return now >= self.armed_at

    def state(self) -> dict:
        return {
            "id": self.deployable_id,
            "owner_id": self.owner_id,
            "weapon_id": self.config.weapon_id,
            "x": self.x,
            "y": self.y,
            "z": self.z,
            "kind": self.kind,
        }


@dataclass
class DeployableSim:
    _next_id: int = 1
    deployables: dict[int, Deployable] = field(default_factory=dict)

    def place(
        self, owner: Entity, config: WeaponConfig, now: float | None = None
    ) -> Deployable:
        now = now if now is not None else time.monotonic()
        arm_seconds = (config.arm_time or 0) / 1000.0
        lifetime = config.lifetime / 1000.0 if config.lifetime else None
        deployable = Deployable(
            deployable_id=self._next_id,
            owner_id=owner.entity_id,
            config=config,
            x=owner.x,
            y=owner.y,
            z=owner.z,
            armed_at=now + arm_seconds,
            trigger_radius=config.trigger_radius or 3.0,
            blast_radius=config.blast_radius or 0.0,
            min_damage=config.min_damage,
            max_damage=config.max_damage,
            expires_at=None if lifetime is None else now + lifetime,
            kind=config.deployable_kind or "mine",
            cover_radius=config.cover_radius or 0.0,
            uses_remaining=config.uses or 1,
        )
        self.deployables[deployable.deployable_id] = deployable
        self._next_id += 1
        return deployable

    def step(
        self,
        entities: list[Entity],
        map_data: MapData,
        now: float | None = None,
    ) -> list[ProjectileOutcome]:
        from iron_front.server.combat.damage import entities_in_blast

        now = now if now is not None else time.monotonic()
        outcomes: list[ProjectileOutcome] = []
        for deployable_id, deployable in list(self.deployables.items()):
            if deployable.expires_at is not None and now >= deployable.expires_at:
                del self.deployables[deployable_id]
                continue
            if not deployable.is_mine or not deployable.is_armed(now):
                continue

            triggered = any(
                entity.entity_id != deployable.owner_id
                and entity.state is EntityState.ALIVE
                and get_3d_distance(
                    deployable.x, deployable.y, deployable.z, entity.x, entity.y, entity.z
                )
                <= deployable.trigger_radius
                for entity in entities
            )
            if not triggered:
                continue

            hits = entities_in_blast(
                entities,
                deployable.x,
                deployable.y,
                deployable.z,
                deployable.blast_radius,
                deployable.min_damage,
                deployable.max_damage,
                map_data,
            )
            del self.deployables[deployable_id]
            outcomes.append(
                ProjectileOutcome(
                    projectile=Projectile(
                        projectile_id=deployable.deployable_id,
                        owner_id=deployable.owner_id,
                        config=deployable.config,
                        x=deployable.x,
                        y=deployable.y,
                        z=deployable.z,
                        facing=0.0,
                        explosive=True,
                        blast_radius=deployable.blast_radius,
                    ),
                    kind="detonated",
                    hits=hits,
                    x=deployable.x,
                    y=deployable.y,
                    z=deployable.z,
                )
            )
        return outcomes

    def states(self) -> list[dict]:
        return [d.state() for d in self.deployables.values()]

    def resupply_near(self, entity: Entity, reach: float = 3.0) -> Deployable | None:
        """The nearest resupply crate within reach, if any."""
        candidates = [
            d
            for d in self.deployables.values()
            if d.kind == "resupply"
            and get_3d_distance(d.x, d.y, d.z, entity.x, entity.y, entity.z) <= reach
        ]
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda d: get_3d_distance(d.x, d.y, d.z, entity.x, entity.y, entity.z),
        )

    def consume(self, deployable_id: int) -> None:
        self.deployables.pop(deployable_id, None)

    def cover(self) -> list[Deployable]:
        """Placed deployables that block shots. Passed into hit
        resolution so a shield is real cover rather than decoration."""
        return [d for d in self.deployables.values() if d.blocks_line_of_sight]
