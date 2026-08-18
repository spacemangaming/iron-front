from __future__ import annotations

from iron_front.common.mapformat import parse_map
from iron_front.server.combat.damage import apply_damage, respawn
from iron_front.server.entity import EntityState, World

MAP_TEXT = "mapname:t\nmaxx:50\nmaxy:50\nmaxz:10\nplatform:0:50:0:50:0:grass\nspawn:1:1:0\nspawn:40:40:0\n"


def make_world():
    return World(map_data=parse_map(MAP_TEXT))


def test_damage_reduces_hp():
    world = make_world()
    e = world.spawn()
    result = apply_damage(e, 30)
    assert result.killed is False
    assert result.remaining_hp == 70
    assert e.hp == 70


def test_damage_exceeding_hp_kills():
    world = make_world()
    e = world.spawn()
    result = apply_damage(e, 150)
    assert result.killed is True
    assert result.remaining_hp == 0
    assert e.state is EntityState.DEAD


def test_damage_does_not_go_negative():
    world = make_world()
    e = world.spawn()
    apply_damage(e, 150)
    assert e.hp == 0


def test_already_dead_entity_takes_no_further_damage():
    world = make_world()
    e = world.spawn()
    apply_damage(e, 150)
    result = apply_damage(e, 50)
    assert result.killed is False
    assert e.hp == 0


def test_respawn_resets_hp_state_and_position():
    world = make_world()
    e = world.spawn()
    apply_damage(e, 150)
    assert e.state is EntityState.DEAD

    respawn(world, e)
    assert e.state is EntityState.ALIVE
    assert e.hp == 100
    assert (e.x, e.y) in [(1, 1), (40, 40)]


def test_respawn_clears_airborne_state():
    world = make_world()
    e = world.spawn()
    e.airborne = True
    e.vz = 5.0
    respawn(world, e)
    assert e.airborne is False
    assert e.vz == 0.0
