"""Damage -> death -> respawn (Phase 1.5), plus area damage (Phase 2.2)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from iron_front.common.mapformat import MapData
from iron_front.common.rotation import get_3d_distance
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
    # Belt-and-suspenders: server/main.py already vacates the seat the
    # moment an occupant dies, but a respawn must never leave a dead
    # entity's stale vehicle_id/seat pointing at a vehicle it's no longer
    # actually in.
    entity.vehicle_id = None
    entity.seat = None


def blast_damage_at(
    distance: float, radius: float, min_damage: float, max_damage: float
) -> float:
    """Damage falloff from a detonation: max at the centre, linear down to
    `min_damage` at the edge, nothing beyond it.

    Falloff to a floor rather than to zero is deliberate -- catching the
    edge of a grenade should still hurt, and a cliff-edge "0 damage at
    radius + 0.01" reads as a bug to players who can only hear the
    explosion, not see where it landed.
    """
    if distance > radius:
        return 0.0
    if radius <= 0:
        return max_damage
    fraction = distance / radius
    return max_damage - (max_damage - min_damage) * fraction


def entities_in_blast(
    entities: list[Entity],
    x: float,
    y: float,
    z: float,
    radius: float,
    min_damage: float,
    max_damage: float,
    map_data: MapData | None = None,
    cover: Sequence[object] = (),
) -> list[tuple[Entity, float]]:
    """Alive entities inside the blast, each with the damage it takes.

    Walls block a blast (`map_data` given): standing behind cover is the
    counterplay to an explosive, and without occlusion a grenade would
    reach through a building -- which no audio cue could explain to a
    player.
    """
    hits: list[tuple[Entity, float]] = []
    for entity in entities:
        if entity.state is not EntityState.ALIVE:
            continue
        distance = get_3d_distance(x, y, z, entity.x, entity.y, entity.z)
        if distance > radius:
            continue
        if map_data is not None and not blast_reaches(map_data, x, y, z, entity, cover):
            continue
        damage = blast_damage_at(distance, radius, min_damage, max_damage)
        if damage > 0:
            hits.append((entity, damage))
    return hits


def vehicles_in_blast(
    vehicles: list,
    x: float,
    y: float,
    z: float,
    radius: float,
    min_damage: float,
    max_damage: float,
    map_data: MapData | None = None,
    cover: Sequence[object] = (),
) -> list[tuple[object, float]]:
    """Same shape as entities_in_blast, for vehicles (Phase 2.4). A
    parallel function rather than a shared one -- a Vehicle has no
    EntityState to check, just hp/destroyed -- but reuses
    blast_damage_at/blast_reaches unchanged (both only touch x/y/z, which
    a Vehicle has same as an Entity)."""
    hits: list[tuple[object, float]] = []
    for vehicle in vehicles:
        if vehicle.destroyed:
            continue
        distance = get_3d_distance(x, y, z, vehicle.x, vehicle.y, vehicle.z)
        if distance > radius:
            continue
        if map_data is not None and not blast_reaches(map_data, x, y, z, vehicle, cover):
            continue
        damage = blast_damage_at(distance, radius, min_damage, max_damage)
        if damage > 0:
            hits.append((vehicle, damage))
    return hits


BLAST_LOS_SAMPLES = 8


def blast_reaches(
    map_data: MapData,
    x: float,
    y: float,
    z: float,
    entity: Entity,
    cover: Sequence[object] = (),
) -> bool:
    for i in range(1, BLAST_LOS_SAMPLES):
        t = i / BLAST_LOS_SAMPLES
        sample_x = x + (entity.x - x) * t
        sample_y = y + (entity.y - y) * t
        sample_z = z + (entity.z - z) * t
        if map_data.is_blocked(sample_x, sample_y, sample_z):
            return False
        for piece in cover:
            radius = getattr(piece, "cover_radius", 0.0)
            if (sample_x - piece.x) ** 2 + (sample_y - piece.y) ** 2 <= radius**2:
                return False
    return True
