"""Loadout/loot content validation (Phase 4.2) -- the 2.1 loader extends
to two new optional files, with the same fail-loudly strictness."""
from __future__ import annotations

import json

from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_loadouts_data,
    validate_loot_data,
)


def _cat(category: str):
    from types import SimpleNamespace

    return SimpleNamespace(category=category)


WEAPONS = {
    "berkel_ar15": _cat("primary"),
    "grenner_p9": _cat("secondary"),
    "ostmark_m67_frag": _cat("throwable"),
    "kovar_claymore": _cat("deployable"),
}

GOOD_LOADOUTS = {
    "default": {
        "display_name": "Rifleman",
        "weapons": ["berkel_ar15", "grenner_p9"],
        "throws": {"ostmark_m67_frag": 2},
    },
    "breacher": {"display_name": "Breacher", "weapons": ["grenner_p9"]},
}
GOOD_LOOT = {
    "interval_ms": 15000,
    "max_live": 6,
    "items": [{"item": "ostmark_m67_frag", "min": 1, "max": 2}],
}


def test_a_valid_loadout_file_loads_with_typed_presets():
    errors = validate_loadouts_data(GOOD_LOADOUTS, WEAPONS)
    assert errors == []


def test_unknown_weapon_in_a_kit_is_rejected():
    data = json.loads(json.dumps(GOOD_LOADOUTS))
    data["default"]["weapons"].append("berkel_x99")
    errors = validate_loadouts_data(data, WEAPONS)
    assert any("unknown weapon 'berkel_x99'" in e for e in errors)


def test_guns_cannot_be_counted_items():
    data = json.loads(json.dumps(GOOD_LOADOUTS))
    data["default"]["throws"] = {"berkel_ar15": 3}
    errors = validate_loadouts_data(data, WEAPONS)
    assert any("not a consumable" in e for e in errors)


def test_throw_counts_must_be_positive_ints():
    data = json.loads(json.dumps(GOOD_LOADOUTS))
    data["default"]["throws"] = {"ostmark_m67_frag": 0}
    errors = validate_loadouts_data(data, WEAPONS)
    assert any("positive int" in e for e in errors)


def test_a_default_preset_is_required():
    data = {"breacher": {"display_name": "Breacher", "weapons": ["grenner_p9"]}}
    errors = validate_loadouts_data(data, WEAPONS)
    assert any("'default' is required" in e for e in errors)


def test_unknown_preset_keys_are_rejected():
    data = json.loads(json.dumps(GOOD_LOADOUTS))
    data["default"]["weaponz"] = ["berkel_ar15"]
    errors = validate_loadouts_data(data, WEAPONS)
    assert any("unknown key" in e for e in errors)


def test_empty_or_duplicate_kits_are_rejected():
    errors = validate_loadouts_data(
        {"default": {"display_name": "X", "weapons": []}}, WEAPONS
    )
    assert any("non-empty 'weapons'" in e for e in errors)
    errors = validate_loadouts_data(
        {
            "default": {
                "display_name": "X",
                "weapons": ["berkel_ar15", "berkel_ar15"],
            }
        },
        WEAPONS,
    )
    assert any("twice" in e for e in errors)


def test_valid_loot_table_passes():
    assert validate_loot_data(GOOD_LOOT, WEAPONS) == []


def test_loot_table_rejects_guns():
    data = {
        "interval_ms": 15000,
        "max_live": 6,
        "items": [{"item": "berkel_ar15", "min": 1, "max": 1}],
    }
    errors = validate_loot_data(data, WEAPONS)
    assert any("not a consumable" in e for e in errors)


def test_loot_table_rejects_bad_ranges_and_keys():
    data = {
        "interval_ms": 0,
        "max_live": 0,
        "extra": 1,
        "items": [{"item": "ostmark_m67_frag", "min": 3, "max": 2}],
    }
    errors = validate_loot_data(data, WEAPONS)
    assert any("interval_ms" in e for e in errors)
    assert any("max_live" in e for e in errors)
    assert any("unknown key" in e for e in errors)
    assert any("max (2) must be >= min (3)" in e for e in errors)


def test_shipped_content_loads_both_files():
    registry = ContentRegistry.load()
    assert set(registry.loadouts) >= {"default"}
    default = registry.default_loadout()
    assert default.display_name == "Rifleman"
    assert default.starting_throw("ostmark_m67_frag") == 2
    assert registry.loot is not None
    assert registry.loot.max_live >= 1
    assert all(low >= 1 and high >= low for _i, low, high in registry.loot.items)


def _content_dir_without(tmp_path, *drop: str):
    """A copy of the shipped content/ minus the named files -- loadouts
    and loot must be optional, the way ranks.json already is."""
    import shutil

    from iron_front.server.content.loader import DEFAULT_CONTENT_DIR

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    for name in drop:
        (content_dir / name).unlink()
    return content_dir


def test_absent_files_leave_both_systems_off(tmp_path):
    content_dir = _content_dir_without(tmp_path, "loadouts.json", "loot.json")
    registry = ContentRegistry.load(content_dir)
    assert registry.loadouts == {}
    assert registry.default_loadout() is None
    assert registry.loot is None


def test_a_bad_loadout_file_fails_strict_load(tmp_path):
    content_dir = _content_dir_without(tmp_path, "loadouts.json")
    (content_dir / "loadouts.json").write_text(json.dumps({"no_default_here": {}}))
    try:
        ContentRegistry.load(content_dir)
    except ContentError as exc:
        assert any("'default' is required" in str(e) for e in exc.errors)
    else:
        raise AssertionError("strict load should have raised")
