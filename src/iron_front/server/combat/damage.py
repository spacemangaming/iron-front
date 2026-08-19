"""Damage -> death -> respawn (Phase 1.5)."""
from __future__ import annotations

from dataclasses import dataclass

from iron_front.server.entity import Entity, EntityState, World


@dataclass
class DamageResult:
    killed: bool
    remaining_hp: float


def apply_damage(target: Entity, amount: float) -> DamageResult:
    if target.state is not EntityState.ALIVE:
        return DamageResult(killed=False, remaining_hp=target.hp)

    target.hp = max(0.0, target.hp - amount)
    if target.hp <= 0:
        target.state = EntityState.DEAD
        return DamageResult(killed=True, remaining_hp=0.0)
    return DamageResult(killed=False, remaining_hp=target.hp)


def respawn(world: World, entity: Entity) -> None:
    x, y, z = world.next_spawn_point()
    entity.x, entity.y, entity.z = x, y, z
    entity.hp = 100.0
    entity.state = EntityState.ALIVE
    entity.vz = 0.0
    entity.airborne = False
    entity.distance_since_footstep = 0.0
