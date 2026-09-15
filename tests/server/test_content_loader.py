"""Phase 2.1: content registry loading + validation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_ranks_data,
    validate_vehicle_data,
    validate_weapon_data,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTENT_DIR = REPO_ROOT / "content"

VALID_WEAPON = {
    "bullet": True,
    "fire_interval": 350,
    "auto": False,
    "range": 40,
    "min_damage": 18,
    "max_damage": 26,
    "spread": 4,
    "mag_size": 12,
    "ammo_type": "9mm",
    "reload_time": 1800,
    "npc_priority": 5,
    "bulletfall_min": 1,
    "bulletfall_max": 2,
    "thrown": None,
}


def write_weapon(content_dir: Path, weapon_id: str, data: dict) -> Path:
    weapons_dir = content_dir / "weapons"
    weapons_dir.mkdir(parents=True, exist_ok=True)
    path = weapons_dir / f"{weapon_id}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def write_vehicle(content_dir: Path, vehicle_id: str, data: dict) -> Path:
    vehicles_dir = content_dir / "vehicles"
    vehicles_dir.mkdir(parents=True, exist_ok=True)
    path = vehicles_dir / f"{vehicle_id}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


VALID_VEHICLE = {
    "display_name": "Test Buggy",
    "speed": 10,
    "turn_rate": 45,
    "hp": 80,
    "seats": ["driver", "passenger"],
}


# --- validation ------------------------------------------------------------


def test_valid_weapon_has_no_errors():
    assert validate_weapon_data(VALID_WEAPON, "test") == []


def test_missing_required_field_is_reported():
    data = {k: v for k, v in VALID_WEAPON.items() if k != "range"}
    errors = validate_weapon_data(data, "test")
    assert any("missing required field 'range'" in e for e in errors)


def test_unknown_field_is_reported():
    """A typo'd key would otherwise silently take the default -- e.g.
    'mag_sizee' yields a gun that never runs out of ammo."""
    errors = validate_weapon_data({**VALID_WEAPON, "mag_sizee": 30}, "test")
    assert any("unknown field 'mag_sizee'" in e for e in errors)


def test_bool_is_not_accepted_as_a_number():
    """bool subclasses int, so a naive isinstance check would pass this."""
    errors = validate_weapon_data({**VALID_WEAPON, "range": True}, "test")
    assert any("field 'range'" in e for e in errors)


def test_all_type_errors_are_reported_together():
    data = {**VALID_WEAPON, "range": "far", "spread": "wide"}
    errors = validate_weapon_data(data, "test")
    assert len(errors) == 2


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"max_damage": 5}, "below min_damage"),
        ({"min_damage": -1}, "min_damage must be >= 0"),
        ({"fire_interval": 0}, "fire_interval must be > 0"),
        ({"range": 0}, "range must be > 0"),
        ({"spread": 200}, "spread must be between 0 and 180"),
        ({"mag_size": 0}, "mag_size must be > 0"),
        ({"reload_time": -1}, "reload_time must be >= 0"),
        ({"bulletfall_max": 0}, "bulletfall_max is below bulletfall_min"),
    ],
)
def test_range_checks(overrides, expected):
    errors = validate_weapon_data({**VALID_WEAPON, **overrides}, "test")
    assert any(expected in e for e in errors), errors


def test_guided_without_turn_rate_is_rejected():
    errors = validate_weapon_data({**VALID_WEAPON, "guided": True}, "test")
    assert any("guided weapons need a turn_rate" in e for e in errors)


def test_turn_rate_without_guided_is_rejected():
    errors = validate_weapon_data({**VALID_WEAPON, "turn_rate": 70}, "test")
    assert any("turn_rate is set but guided is not true" in e for e in errors)


def test_guided_with_turn_rate_is_accepted():
    errors = validate_weapon_data({**VALID_WEAPON, "guided": True, "turn_rate": 70}, "test")
    assert errors == []


def test_mag_size_without_reload_time_is_rejected():
    data = {**VALID_WEAPON, "reload_time": None}
    errors = validate_weapon_data(data, "test")
    assert any("reload_time is missing" in e for e in errors)


def test_infinite_ammo_weapon_needs_no_reload_time():
    data = {**VALID_WEAPON, "mag_size": None, "reload_time": None}
    assert validate_weapon_data(data, "test") == []


def test_non_object_json_is_rejected():
    assert validate_weapon_data([1, 2, 3], "test") != []


# --- registry --------------------------------------------------------------


def test_ships_content_loads_clean():
    """The roster in content/ must always pass its own validator."""
    registry = ContentRegistry.load(CONTENT_DIR)
    assert registry.errors == []
    assert "grenner_p9" in registry.weapons


def test_weapon_id_comes_from_the_filename(tmp_path):
    write_weapon(tmp_path, "kovar_m50", VALID_WEAPON)
    registry = ContentRegistry.load(tmp_path)
    assert registry.weapon("kovar_m50").weapon_id == "kovar_m50"


def test_strict_load_raises_with_every_error(tmp_path):
    write_weapon(tmp_path, "good", VALID_WEAPON)
    write_weapon(tmp_path, "bad", {**VALID_WEAPON, "range": -1})
    write_weapon(tmp_path, "worse", {**VALID_WEAPON, "spread": 900})

    with pytest.raises(ContentError) as exc:
        ContentRegistry.load(tmp_path)
    assert len(exc.value.errors) == 2


def test_non_strict_load_keeps_the_good_files(tmp_path):
    write_weapon(tmp_path, "good", VALID_WEAPON)
    write_weapon(tmp_path, "bad", {**VALID_WEAPON, "range": -1})

    registry = ContentRegistry.load(tmp_path, strict=False)
    assert "good" in registry.weapons
    assert "bad" not in registry.weapons
    assert registry.errors


def test_malformed_json_is_an_error_not_a_crash(tmp_path):
    (tmp_path / "weapons").mkdir(parents=True)
    (tmp_path / "weapons" / "broken.json").write_text("{ not json", encoding="utf-8")

    registry = ContentRegistry.load(tmp_path, strict=False)
    assert any("cannot read" in e for e in registry.errors)


def test_empty_weapons_dir_is_an_error(tmp_path):
    (tmp_path / "weapons").mkdir(parents=True)
    with pytest.raises(ContentError):
        ContentRegistry.load(tmp_path)


def test_unknown_weapon_lookup_lists_what_is_available(tmp_path):
    write_weapon(tmp_path, "grenner_p9", VALID_WEAPON)
    registry = ContentRegistry.load(tmp_path)
    with pytest.raises(ContentError) as exc:
        registry.weapon("nonexistent")
    assert "grenner_p9" in str(exc.value)


def test_maps_are_indexed_and_parsed_lazily():
    registry = ContentRegistry.load(CONTENT_DIR)
    assert "proving_ground" in registry.map_paths
    map_data = registry.map("proving_ground")
    # Cached: the second call hands back the same parsed object.
    assert registry.map("proving_ground") is map_data


def test_unknown_map_is_an_error():
    registry = ContentRegistry.load(CONTENT_DIR)
    with pytest.raises(ContentError):
        registry.map("no_such_map")


def test_failed_reload_leaves_live_content_intact(tmp_path):
    """Hot-reload (Phase 6.5) must not take the running roster down when
    a dev publishes a broken edit."""
    path = write_weapon(tmp_path, "good", VALID_WEAPON)
    registry = ContentRegistry.load(tmp_path)
    before = registry.weapon("good")

    path.write_text(json.dumps({**VALID_WEAPON, "range": -5}), encoding="utf-8")
    with pytest.raises(ContentError):
        registry.reload()

    assert registry.weapon("good") is before


def test_reload_picks_up_new_content(tmp_path):
    write_weapon(tmp_path, "good", VALID_WEAPON)
    registry = ContentRegistry.load(tmp_path)
    assert "kovar_m50" not in registry.weapons

    write_weapon(tmp_path, "kovar_m50", VALID_WEAPON)
    registry.reload()
    assert "kovar_m50" in registry.weapons


def test_reference_weapons_still_load(tmp_path):
    """ZHA's own weapon JSONs are the field-name contract for this schema
    (README §7 / plan 2.1) -- they must keep validating clean."""
    reference_dir = (
        REPO_ROOT / "references" / "zero_hour_assault_src" / "server" / "data" / "weapons"
    )
    if not reference_dir.is_dir():
        pytest.skip("reference tree not present")

    for path in sorted(reference_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        errors = validate_weapon_data(data, path.stem)
        assert errors == [], f"{path.name}: {errors}"


# --- thrown sub-schema -----------------------------------------------------

THROWN = {"range": 15, "min_damage": 70, "max_damage": 120, "speedtime": 50, "spread": 3}


def test_thrown_stats_validate():
    assert validate_weapon_data({**VALID_WEAPON, "thrown": THROWN}, "test") == []


def test_thrown_unknown_field_is_reported():
    data = {**VALID_WEAPON, "thrown": {**THROWN, "reach": 4}}
    errors = validate_weapon_data(data, "test")
    assert any("unknown field 'thrown.reach'" in e for e in errors)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"range": 0}, "thrown.range must be > 0"),
        ({"min_damage": -1}, "thrown.min_damage must be >= 0"),
        ({"max_damage": 1}, "thrown.max_damage is below"),
        ({"spread": 400}, "thrown.spread must be between"),
        ({"range": "far"}, "field 'thrown.range' must be"),
    ],
)
def test_thrown_range_checks(overrides, expected):
    data = {**VALID_WEAPON, "thrown": {**THROWN, **overrides}}
    errors = validate_weapon_data(data, "test")
    assert any(expected in e for e in errors), errors


def test_thrown_stats_reach_the_config(tmp_path):
    write_weapon(tmp_path, "kovar_tomahawk", {**VALID_WEAPON, "thrown": THROWN})
    registry = ContentRegistry.load(tmp_path)
    assert registry.weapon("kovar_tomahawk").thrown == THROWN


# --- vehicles (Phase 2.4) ---------------------------------------------------


def test_valid_vehicle_has_no_errors():
    assert validate_vehicle_data(VALID_VEHICLE, "test") == []


def test_vehicle_missing_required_field_is_reported():
    data = {k: v for k, v in VALID_VEHICLE.items() if k != "speed"}
    errors = validate_vehicle_data(data, "test")
    assert any("missing required field 'speed'" in e for e in errors)


def test_vehicle_unknown_field_is_reported():
    errors = validate_vehicle_data({**VALID_VEHICLE, "spede": 10}, "test")
    assert any("unknown field 'spede'" in e for e in errors)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"speed": 0}, "speed must be > 0"),
        ({"turn_rate": -1}, "turn_rate must be > 0"),
        ({"hp": 0}, "hp must be > 0"),
        ({"seats": []}, "seats must be a non-empty list"),
        ({"seats": [1, 2]}, "seats must be a non-empty list"),
    ],
)
def test_vehicle_range_checks(overrides, expected):
    errors = validate_vehicle_data({**VALID_VEHICLE, **overrides}, "test")
    assert any(expected in e for e in errors), errors


def test_vehicle_mounted_weapon_without_weapon_seat_is_rejected():
    data = {**VALID_VEHICLE, "mounted_weapon_id": "grenner_p9"}
    errors = validate_vehicle_data(data, "test", known_weapons={"grenner_p9"})
    assert any("weapon_seat is missing" in e for e in errors)


def test_vehicle_weapon_seat_without_mounted_weapon_is_rejected():
    data = {**VALID_VEHICLE, "weapon_seat": "gunner"}
    errors = validate_vehicle_data(data, "test")
    assert any("mounted_weapon_id is missing" in e for e in errors)


def test_vehicle_weapon_seat_must_be_one_of_seats():
    data = {**VALID_VEHICLE, "mounted_weapon_id": "grenner_p9", "weapon_seat": "gunner"}
    errors = validate_vehicle_data(data, "test", known_weapons={"grenner_p9"})
    assert any("is not one of seats" in e for e in errors)


def test_vehicle_mounted_weapon_must_be_a_known_weapon():
    data = {
        **VALID_VEHICLE,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "not_a_real_weapon",
        "weapon_seat": "gunner",
    }
    errors = validate_vehicle_data(data, "test", known_weapons={"grenner_p9"})
    assert any("unknown mounted_weapon_id" in e for e in errors)


def test_vehicle_mounted_weapon_valid_combo_is_accepted():
    data = {
        **VALID_VEHICLE,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "grenner_p9",
        "weapon_seat": "gunner",
    }
    assert validate_vehicle_data(data, "test", known_weapons={"grenner_p9"}) == []


def test_vehicle_non_object_json_is_rejected():
    assert validate_vehicle_data([1, 2, 3], "test") != []


def test_vehicle_turreted_without_mounted_weapon_is_rejected():
    data = {**VALID_VEHICLE, "turreted": True}
    errors = validate_vehicle_data(data, "test")
    assert any("turreted is set but the vehicle has no mounted_weapon_id" in e for e in errors)


def test_vehicle_turreted_with_mounted_weapon_is_accepted():
    data = {
        **VALID_VEHICLE,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "grenner_p9",
        "weapon_seat": "gunner",
        "turreted": True,
    }
    assert validate_vehicle_data(data, "test", known_weapons={"grenner_p9"}) == []


def test_vehicle_unknown_terrain_is_rejected():
    # "air" used to be the unknown-terrain example here; it's a real
    # terrain since Phase 2.5, so the negative case moved to a name that
    # will stay meaningless.
    data = {**VALID_VEHICLE, "terrain": "lava"}
    errors = validate_vehicle_data(data, "test")
    assert any("unknown terrain 'lava'" in e for e in errors)


def test_vehicle_water_terrain_is_accepted():
    data = {**VALID_VEHICLE, "terrain": "water"}
    assert validate_vehicle_data(data, "test") == []


# --- air vehicles (Phase 2.5) ----------------------------------------------


def _air_vehicle(**overrides):
    data = {
        **VALID_VEHICLE,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 4,
        "max_altitude": 45,
        "climb_rate": 7,
    }
    data.update(overrides)
    return data


def test_air_vehicle_with_all_fields_is_accepted():
    assert validate_vehicle_data(_air_vehicle(), "test") == []


def test_air_vehicle_missing_climb_fields_is_rejected():
    for key in ("min_altitude", "max_altitude", "climb_rate"):
        data = {k: v for k, v in _air_vehicle().items() if k != key}
        errors = validate_vehicle_data(data, "test")
        assert any(f"terrain 'air' requires {key}" in e for e in errors), key


def test_air_vehicle_altitudes_must_stack():
    errors = validate_vehicle_data(_air_vehicle(min_altitude=50, max_altitude=45), "test")
    assert any("max_altitude (45) must be above min_altitude (50)" in e for e in errors)


def test_air_vehicle_min_altitude_must_be_positive():
    errors = validate_vehicle_data(_air_vehicle(min_altitude=0), "test")
    assert any("min_altitude must be > 0" in e for e in errors)


def test_air_vehicle_climb_rate_must_be_positive():
    errors = validate_vehicle_data(_air_vehicle(climb_rate=0), "test")
    assert any("climb_rate must be > 0" in e for e in errors)


def test_altitude_fields_are_air_only():
    for key in ("min_altitude", "max_altitude", "climb_rate"):
        data = {**VALID_VEHICLE, key: 10}
        errors = validate_vehicle_data(data, "test")
        assert any(f"{key} is only meaningful on a terrain 'air' vehicle" in e for e in errors), key


def test_fixed_wing_is_air_only():
    errors = validate_vehicle_data({**VALID_VEHICLE, "fixed_wing": True}, "test")
    assert any("fixed_wing is only meaningful on a terrain 'air' vehicle" in e for e in errors)


def test_ships_vehicle_content_loads_clean():
    """The vehicle roster in content/ must always pass its own validator."""
    registry = ContentRegistry.load(CONTENT_DIR)
    assert registry.errors == []
    assert "voss_scout_buggy" in registry.vehicles
    assert "roskam_apc" in registry.vehicles
    assert "stahl_mbt" in registry.vehicles
    assert "roskam_patrol_boat" in registry.vehicles
    assert registry.vehicle("roskam_patrol_boat").terrain == "water"


def test_vehicle_id_comes_from_the_filename(tmp_path):
    write_weapon(tmp_path, "grenner_p9", VALID_WEAPON)
    write_vehicle(tmp_path, "voss_scout_buggy", VALID_VEHICLE)
    registry = ContentRegistry.load(tmp_path)
    assert registry.vehicle("voss_scout_buggy").vehicle_id == "voss_scout_buggy"


def test_missing_vehicles_dir_is_not_an_error(tmp_path):
    write_weapon(tmp_path, "grenner_p9", VALID_WEAPON)
    registry = ContentRegistry.load(tmp_path)
    assert registry.errors == []
    assert registry.vehicles == {}


def test_unknown_vehicle_lookup_lists_what_is_available(tmp_path):
    write_weapon(tmp_path, "grenner_p9", VALID_WEAPON)
    registry = ContentRegistry.load(tmp_path)
    with pytest.raises(ContentError, match="unknown vehicle 'nope'"):
        registry.vehicle("nope")


def test_vehicle_mounted_weapon_cross_check_against_real_registry(tmp_path):
    write_weapon(tmp_path, "grenner_p9", VALID_WEAPON)
    write_vehicle(
        tmp_path,
        "armed_buggy",
        {
            **VALID_VEHICLE,
            "seats": ["driver", "gunner"],
            "mounted_weapon_id": "not_loaded",
            "weapon_seat": "gunner",
        },
    )
    with pytest.raises(ContentError) as exc:
        ContentRegistry.load(tmp_path)
    assert any("unknown mounted_weapon_id" in e for e in exc.value.errors)


# --- ranks (Phase 4.1) ------------------------------------------------------


def _valid_ranks():
    return {
        "kill_xp": 100,
        "ranks": [
            {"name": "Recruit", "xp": 0},
            {"name": "Private", "xp": 500},
            {"name": "Corporal", "xp": 1500},
        ],
    }


def test_ranks_file_missing_leaves_progression_off(tmp_path):
    content = tmp_path / "content"
    (content / "weapons").mkdir(parents=True)
    (content / "weapons" / "gun.json").write_text(json.dumps(VALID_WEAPON))
    registry = ContentRegistry.load(content, strict=False)
    assert registry.ranks is None
    assert registry.kill_xp == 0


def test_shipped_ranks_load_with_ladder_and_kill_xp():
    registry = ContentRegistry.load(CONTENT_DIR)
    assert registry.ranks is not None
    assert len(registry.ranks) == 11
    assert registry.ranks.rank_for(0).name == "Recruit"
    assert registry.ranks.rank_for(10**9).name == "General"
    assert registry.kill_xp == 100


def test_ranks_not_an_object_is_reported(tmp_path):
    errors = validate_ranks_data([1, 2, 3])
    assert any("expected a JSON object" in e for e in errors)


def test_ranks_missing_ranks_field_is_reported(tmp_path):
    errors = validate_ranks_data({"kill_xp": 100})
    assert any("missing required field 'ranks'" in e for e in errors)


def test_ranks_first_rank_must_sit_at_zero():
    errors = validate_ranks_data({"ranks": [{"name": "Recruit", "xp": 100}]})
    assert any("first rank must sit at xp 0" in e for e in errors)


def test_ranks_must_ascending():
    data = {
        "ranks": [
            {"name": "Recruit", "xp": 0},
            {"name": "Private", "xp": 500},
            {"name": "Corporal", "xp": 500},
        ]
    }
    errors = validate_ranks_data(data)
    assert any("must be above the previous rank's" in e for e in errors)


def test_ranks_duplicate_names_are_reported():
    data = {
        "ranks": [
            {"name": "Recruit", "xp": 0},
            {"name": "Recruit", "xp": 500},
        ]
    }
    errors = validate_ranks_data(data)
    assert any("duplicate rank name 'Recruit'" in e for e in errors)


def test_ranks_unknown_fields_are_reported():
    errors = validate_ranks_data({**_valid_ranks(), "colour": "red"})
    assert any("unknown field 'colour'" in e for e in errors)
    entry_errors = validate_ranks_data(
        {"ranks": [{"name": "Recruit", "xp": 0, "colour": "red"}]}
    )
    assert any("unknown field 'colour'" in e for e in entry_errors)


def test_ranks_entry_missing_name_or_xp_is_reported():
    errors = validate_ranks_data({"ranks": [{"name": "Recruit"}, {"xp": 500}]})
    assert any("rank 0: missing required field 'xp'" in e for e in errors)
    assert any("rank 1: missing required field 'name'" in e for e in errors)


def test_ranks_negative_xp_is_reported():
    errors = validate_ranks_data({"ranks": [{"name": "Recruit", "xp": -5}]})
    assert any("xp must be >= 0" in e for e in errors)


def test_ranks_bad_kill_xp_is_reported():
    assert any("kill_xp" in e for e in validate_ranks_data({**_valid_ranks(), "kill_xp": -1}))
    assert any(
        "kill_xp" in e for e in validate_ranks_data({**_valid_ranks(), "kill_xp": "lots"})
    )


def test_valid_ranks_produce_no_errors():
    assert validate_ranks_data(_valid_ranks()) == []
