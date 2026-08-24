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
from dataclasses import dataclass, field

from iron_front.common.mapformat import MapData
from iron_front.common.rotation import calculate_theta, get_3d_distance
from iron_front.server.combat.weapon import WeaponConfig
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
    stopped: bool = False
    """A fused projectile that has landed but not yet gone off -- a
    grenade on the ground still ticking."""
    landed_this_step: bool = False
    """Set for the one step on which it came to rest, so the server can
    emit the landing sound. A grenade you can hear land is a grenade you
    can still run from."""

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
    projectile: Projectile, entities: list[Entity], map_data: MapData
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
    )
    return ProjectileOutcome(
        projectile=projectile,
        kind="detonated",
        hits=hits,
        x=projectile.x,
        y=projectile.y,
        z=projectile.z,
    )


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
    """A placed mine/claymore: arms after a delay, then detonates when an
    entity other than its owner comes within trigger range."""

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
            if not deployable.is_armed(now):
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
