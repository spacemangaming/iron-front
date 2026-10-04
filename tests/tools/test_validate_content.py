"""Plan 2.6: the content validator has to actually fail on bad content,
not just pass on good content."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

from validate_content import validate, validate_map_geometry

from iron_front.common.mapformat import parse_map

CONTENT_DIR = REPO_ROOT / "content"
SOUNDS_DIR = REPO_ROOT / "sounds"

WEAPON = {
    "bullet": True,
    "fire_interval": 350,
    "auto": False,
    "range": 40,
    "min_damage": 18,
    "max_damage": 26,
    "spread": 4,
}


def build_content(tmp_path: Path, weapons: dict, sound_map: dict, map_text: str = "") -> Path:
    content = tmp_path / "content"
    (content / "weapons").mkdir(parents=True)
    (content / "sounds").mkdir(parents=True)
    (content / "maps").mkdir(parents=True)

    for weapon_id, data in weapons.items():
        (content / "weapons" / f"{weapon_id}.json").write_text(json.dumps(data), encoding="utf-8")
    (content / "sounds" / "weapons.json").write_text(json.dumps(sound_map), encoding="utf-8")
    (content / "sounds" / "footsteps.json").write_text(
        json.dumps({"concrete": ["step.ogg"]}), encoding="utf-8"
    )
    if map_text:
        (content / "maps" / "test.map").write_text(map_text, encoding="utf-8")
    return content


def build_sounds(tmp_path: Path, filenames: list[str]) -> Path:
    sounds = tmp_path / "sounds"
    sounds.mkdir(parents=True)
    for name in filenames:
        (sounds / name).write_bytes(b"")
    return sounds


@pytest.mark.requires_sound_library
def test_shipped_content_passes():
    """The real content/ + sounds/ must always validate -- this is the
    check that runs in CI and before packing."""
    if not SOUNDS_DIR.is_dir():
        pytest.skip("sound library not present on this machine")
    assert validate(CONTENT_DIR, SOUNDS_DIR) == []


def test_missing_sound_file_is_caught(tmp_path):
    content = build_content(
        tmp_path,
        {"gun": WEAPON},
        {"gun": {"fire": ["nonexistent.ogg"]}},
    )
    sounds = build_sounds(tmp_path, ["step.ogg"])
    problems = validate(content, sounds)
    assert any("nonexistent.ogg" in p for p in problems)


def test_weapon_with_no_fire_sound_is_caught(tmp_path):
    """A silent gun is the accessibility bug this whole tool exists for."""
    content = build_content(tmp_path, {"gun": WEAPON}, {})
    sounds = build_sounds(tmp_path, ["step.ogg"])
    problems = validate(content, sounds)
    assert any("no 'fire' sound" in p for p in problems)


def test_explosive_without_an_explode_sound_is_caught(tmp_path):
    grenade = {
        **WEAPON,
        "bullet": False,
        "behavior": "explosive",
        "blast_radius": 8,
        "fuse_time": 2500,
    }
    content = build_content(
        tmp_path, {"nade": grenade}, {"nade": {"fire": ["throw.ogg"]}}
    )
    sounds = build_sounds(tmp_path, ["throw.ogg", "step.ogg"])
    problems = validate(content, sounds)
    assert any("no 'explode' sound" in p for p in problems)


def test_deployable_needs_deploy_and_explode(tmp_path):
    mine = {
        **WEAPON,
        "bullet": False,
        "behavior": "deployable",
        "trigger_radius": 4,
        "blast_radius": 9,
    }
    content = build_content(tmp_path, {"mine": mine}, {"mine": {"fire": ["plant.ogg"]}})
    sounds = build_sounds(tmp_path, ["plant.ogg", "step.ogg"])
    problems = validate(content, sounds)
    assert any("no 'deploy' sound" in p for p in problems)
    assert any("no 'explode' sound" in p for p in problems)


def test_throwable_weapon_needs_a_throw_sound(tmp_path):
    knife = {
        **WEAPON,
        "bullet": False,
        "behavior": "melee",
        "thrown": {"range": 18, "min_damage": 60, "max_damage": 110, "speedtime": 37},
    }
    content = build_content(tmp_path, {"knife": knife}, {"knife": {"fire": ["swing.ogg"]}})
    sounds = build_sounds(tmp_path, ["swing.ogg", "step.ogg"])
    problems = validate(content, sounds)
    assert any("no 'throw' sound" in p for p in problems)


def test_the_default_fallback_satisfies_a_weapon_with_no_mapping(tmp_path):
    """A newly authored weapon should be audible via `_default` rather
    than silent -- that's what the fallback entry is for."""
    content = build_content(
        tmp_path,
        {"gun": WEAPON},
        {"_default": {"fire": ["generic.ogg"]}},
    )
    sounds = build_sounds(tmp_path, ["generic.ogg", "step.ogg"])
    assert validate(content, sounds) == []


def test_map_surface_without_footsteps_is_caught(tmp_path):
    map_text = """mapname:test
maxx:50
maxy:50
maxz:20
platform:0:50:0:50:0:0:unmapped_surface
spawn:5:5:0
"""
    content = build_content(
        tmp_path, {"gun": WEAPON}, {"gun": {"fire": ["bang.ogg"]}}, map_text
    )
    sounds = build_sounds(tmp_path, ["bang.ogg", "step.ogg"])
    problems = validate(content, sounds)
    assert any("no footstep sound for surface 'unmapped_surface'" in p for p in problems)


def test_map_ambience_pointing_at_a_missing_file_is_caught(tmp_path):
    map_text = """mapname:test
maxx:50
maxy:50
maxz:20
platform:0:50:0:50:0:0:concrete
amb:0:50:0:50:0:20:missing_ambience.ogg:20
spawn:5:5:0
"""
    content = build_content(
        tmp_path, {"gun": WEAPON}, {"gun": {"fire": ["bang.ogg"]}}, map_text
    )
    sounds = build_sounds(tmp_path, ["bang.ogg", "step.ogg"])
    problems = validate(content, sounds)
    assert any("missing_ambience.ogg" in p for p in problems)


def test_map_geometry_rejects_unusable_player_spawns():
    data = parse_map(
        "mapname:test\nmaxx:20\nmaxy:20\nmaxz:10\n"
        "platform:0:20:0:20:0:concrete\n"
        "platform:8:12:8:12:0:5:wallbrick\n"
        "spawn:10:10:0\n"
    )
    problems = validate_map_geometry(
        "test", data, SimpleNamespace(vehicles={})  # type: ignore[arg-type]
    )
    assert any("at least two player spawns" in problem for problem in problems)
    assert any("spawn 1 is not on walkable terrain" in problem for problem in problems)


def test_map_geometry_rejects_vehicle_terrain_mismatch():
    data = parse_map(
        "mapname:test\nmaxx:20\nmaxy:20\nmaxz:10\n"
        "platform:0:20:0:20:0:water\n"
        "spawn:2:2:0\nspawn:18:18:0\nvehicle:10:10:0:truck\n"
    )
    registry = SimpleNamespace(vehicles={"truck": SimpleNamespace(terrain="ground")})
    problems = validate_map_geometry("test", data, registry)  # type: ignore[arg-type]
    assert any("ground vehicle spawn 1 is on water" in problem for problem in problems)


def test_map_geometry_rejects_out_of_bounds_content():
    data = parse_map(
        "mapname:test\nmaxx:20\nmaxy:20\nmaxz:10\n"
        "platform:0:25:0:20:0:concrete\nspawn:2:2:0\nspawn:22:18:0\n"
    )
    problems = validate_map_geometry(
        "test", data, SimpleNamespace(vehicles={})  # type: ignore[arg-type]
    )
    assert any("platform 1 extends outside map bounds" in problem for problem in problems)
    assert any("spawn 2 is outside map bounds" in problem for problem in problems)


def test_walls_do_not_need_footstep_sounds(tmp_path):
    """You don't walk on a wall -- requiring footsteps for wall tiletypes
    would be noise in the report."""
    map_text = """mapname:test
maxx:50
maxy:50
maxz:20
platform:0:50:0:50:0:0:concrete
platform:0:50:10:11:0:20:wallbrick
spawn:5:5:0
"""
    content = build_content(
        tmp_path, {"gun": WEAPON}, {"gun": {"fire": ["bang.ogg"]}}, map_text
    )
    sounds = build_sounds(tmp_path, ["bang.ogg", "step.ogg"])
    assert not any("wallbrick" in p for p in validate(content, sounds))


def test_invalid_weapon_config_is_reported(tmp_path):
    content = build_content(
        tmp_path,
        {"broken": {**WEAPON, "range": -5}},
        {"_default": {"fire": ["generic.ogg"]}},
    )
    sounds = build_sounds(tmp_path, ["generic.ogg", "step.ogg"])
    assert any("range must be > 0" in p for p in validate(content, sounds))


def test_missing_sounds_dir_is_reported_not_crashed(tmp_path):
    content = build_content(
        tmp_path, {"gun": WEAPON}, {"gun": {"fire": ["bang.ogg"]}}
    )
    problems = validate(content, tmp_path / "no_such_dir")
    assert any("sounds directory not found" in p for p in problems)


def test_pack_mode_validates_against_the_archive(tmp_path):
    """With a packed archive supplied (--pack, the shipped form of the
    library), existence checks go against its entries instead of the raw
    directory -- so CI can validate the artifact the client actually
    plays from."""
    from iron_front.common.soundpack import PackWriter, SoundPack

    content = build_content(
        tmp_path,
        weapons={"test_gun": WEAPON},
        sound_map={"test_gun": {"fire": ["shot.ogg"]}},
    )
    sounds = build_sounds(tmp_path, ["shot.ogg", "step.ogg"])
    packed = tmp_path / "sounds.dat"
    PackWriter("key-at-least-16-chars").pack_directory(sounds, packed)

    with SoundPack(packed, "key-at-least-16-chars") as pack:
        assert validate(content, tmp_path / "does-not-exist", pack=pack) == []

        # And a mapping the archive doesn't contain is caught the same
        # way the directory mode catches it.
        (content / "sounds" / "weapons.json").write_text(
            json.dumps({"test_gun": {"fire": ["missing.ogg"]}}), encoding="utf-8"
        )
        problems = validate(content, tmp_path / "does-not-exist", pack=pack)
    assert any("sound file not found" in p and "missing.ogg" in p for p in problems)
