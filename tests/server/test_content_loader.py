"""Phase 2.1: content registry loading + validation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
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
