from __future__ import annotations

import random
from pathlib import Path

import pytest

from iron_front.common.mapformat import parse_map
from iron_front.server.combat.weapon import (
    WeaponConfig,
    WeaponState,
    load_weapon_config,
    resolve_hitscan,
)
from iron_front.server.entity import Entity, EntityState

REPO_ROOT = Path(__file__).resolve().parents[2]
OWN_WEAPON = REPO_ROOT / "content" / "weapons" / "grenner_p9.json"
REFERENCE_WEAPONS_DIR = (
    REPO_ROOT / "references" / "zero_hour_assault_src" / "server" / "data" / "weapons"
)

OPEN_MAP = parse_map("mapname:t\nmaxx:100\nmaxy:100\nmaxz:10\nplatform:0:100:0:100:0:grass")

WALLED_MAP = parse_map(
    "mapname:t\nmaxx:100\nmaxy:100\nmaxz:10\n"
    "platform:0:100:0:100:0:grass\n"
    "platform:10:11:0:100:0:8:wallbrick"
)


def make_entity(entity_id, x, y, facing=0.0, state=EntityState.ALIVE):
    e = Entity(entity_id=entity_id, x=x, y=y, facing=facing)
    e.state = state
    return e


def test_load_own_weapon_config():
    config = load_weapon_config(str(OWN_WEAPON))
    assert config.bullet is True
    assert config.mag_size == 12
    assert config.ammo_type == "9mm"


def test_weapon_id_derived_from_filename():
    config = load_weapon_config(str(OWN_WEAPON))
    assert config.weapon_id == "grenner_p9"


@pytest.mark.skipif(not REFERENCE_WEAPONS_DIR.exists(), reason="reference tree not present")
@pytest.mark.parametrize(
    "filename", ["gsg5.json", "wooden_sword.json", "fnhfnp45.json"]
)
def test_loads_real_reference_weapon_configs(filename):
    path = REFERENCE_WEAPONS_DIR / filename
    if not path.exists():
        pytest.skip(f"{filename} not in reference tree")
    config = load_weapon_config(str(path))
    assert isinstance(config, WeaponConfig)
    assert config.range >= 0


PISTOL = WeaponConfig(
    weapon_id="test_pistol",
    bullet=True,
    fire_interval=350,
    auto=False,
    range=40,
    min_damage=18,
    max_damage=26,
    spread=4,
    mag_size=3,
    ammo_type="9mm",
    reload_time=1000,
)

MELEE = WeaponConfig(
    weapon_id="test_melee",
    bullet=False,
    fire_interval=1200,
    auto=False,
    range=5,
    min_damage=30,
    max_damage=35,
    spread=3,
    mag_size=None,
    ammo_type=None,
    reload_time=None,
)


class TestWeaponState:
    def test_initial_ammo_equals_mag_size(self):
        state = WeaponState(config=PISTOL)
        assert state.ammo == 3

    def test_can_fire_initially(self):
        state = WeaponState(config=PISTOL)
        assert state.can_fire(now=0.0) is True

    def test_consume_shot_decrements_ammo_and_sets_cooldown(self):
        state = WeaponState(config=PISTOL)
        state.consume_shot(now=0.0)
        assert state.ammo == 2
        assert state.can_fire(now=0.1) is False  # within 350ms cooldown

    def test_can_fire_again_after_cooldown_elapses(self):
        state = WeaponState(config=PISTOL)
        state.consume_shot(now=0.0)
        assert state.can_fire(now=0.36) is True

    def test_ammo_exhausted_cannot_fire(self):
        state = WeaponState(config=PISTOL)
        for i in range(3):
            state.consume_shot(now=i * 1.0)
        assert state.ammo == 0
        assert state.can_fire(now=10.0) is False

    def test_start_reload_then_update_refills_ammo(self):
        state = WeaponState(config=PISTOL)
        state.consume_shot(now=0.0)
        assert state.start_reload(now=0.0) is True
        assert state.reloading is True
        assert state.can_fire(now=0.5) is False  # reload_time=1000ms, not done yet
        state.update(now=1.1)
        assert state.reloading is False
        assert state.ammo == 3

    def test_cannot_reload_while_reloading(self):
        state = WeaponState(config=PISTOL)
        state.start_reload(now=0.0)
        assert state.start_reload(now=0.1) is False

    def test_infinite_ammo_weapon_never_runs_out(self):
        state = WeaponState(config=MELEE)
        assert state.infinite_ammo is True
        for i in range(50):
            assert state.can_fire(now=i * 2.0) is True
            state.consume_shot(now=i * 2.0)

    def test_infinite_ammo_weapon_cannot_reload(self):
        state = WeaponState(config=MELEE)
        assert state.start_reload(now=0.0) is False


class TestResolveHitscan:
    def test_hits_target_directly_ahead_in_range(self):
        shooter = make_entity(1, 0, 0, facing=0.0)  # facing north
        target = make_entity(2, 0, 10)  # directly north
        hit, damage = resolve_hitscan(shooter, [target], PISTOL, OPEN_MAP, random.Random(0))
        assert hit is target
        assert PISTOL.min_damage <= damage <= PISTOL.max_damage

    def test_no_hit_when_target_outside_spread_cone(self):
        shooter = make_entity(1, 0, 0, facing=0.0)
        target = make_entity(2, 10, 0)  # due east -- 90 degrees off, spread is 4
        hit, _ = resolve_hitscan(shooter, [target], PISTOL, OPEN_MAP)
        assert hit is None

    def test_no_hit_when_target_beyond_range(self):
        shooter = make_entity(1, 0, 0, facing=0.0)
        target = make_entity(2, 0, 1000)  # far beyond range=40
        hit, _ = resolve_hitscan(shooter, [target], PISTOL, OPEN_MAP)
        assert hit is None

    def test_no_hit_through_wall(self):
        shooter = make_entity(1, 5, 50, facing=90.0)  # facing east
        target = make_entity(2, 20, 50)  # east, past the wall at x=10-11
        hit, _ = resolve_hitscan(shooter, [target], PISTOL, WALLED_MAP)
        assert hit is None

    def test_hit_when_no_wall_between(self):
        shooter = make_entity(1, 5, 50, facing=90.0)
        target = make_entity(2, 9, 50)  # east, before the wall
        hit, _ = resolve_hitscan(shooter, [target], PISTOL, WALLED_MAP)
        assert hit is target

    def test_dead_target_is_ignored(self):
        shooter = make_entity(1, 0, 0, facing=0.0)
        target = make_entity(2, 0, 10, state=EntityState.DEAD)
        hit, _ = resolve_hitscan(shooter, [target], PISTOL, OPEN_MAP)
        assert hit is None

    def test_shooter_never_hits_self(self):
        shooter = make_entity(1, 0, 0, facing=0.0)
        hit, _ = resolve_hitscan(shooter, [shooter], PISTOL, OPEN_MAP)
        assert hit is None

    def test_picks_nearest_of_multiple_candidates(self):
        shooter = make_entity(1, 0, 0, facing=0.0)
        far = make_entity(2, 0, 20)
        near = make_entity(3, 0, 5)
        hit, _ = resolve_hitscan(shooter, [far, near], PISTOL, OPEN_MAP)
        assert hit is near
