from __future__ import annotations

import json
import random

from iron_front.common.soundmap import SoundRegistry


def make_registry(tmp_path, footsteps=None, weapons=None):
    footsteps_path = tmp_path / "footsteps.json"
    weapons_path = tmp_path / "weapons.json"
    footsteps_path.write_text(json.dumps(footsteps or {}))
    weapons_path.write_text(json.dumps(weapons or {}))
    return SoundRegistry(footsteps_path=footsteps_path, weapons_path=weapons_path)


def test_resolve_footstep_returns_one_of_the_candidates(tmp_path):
    registry = make_registry(tmp_path, footsteps={"grass": ["a.ogg", "b.ogg", "c.ogg"]})
    result = registry.resolve_footstep("grass")
    assert result in {"a.ogg", "b.ogg", "c.ogg"}


def test_resolve_footstep_is_case_insensitive(tmp_path):
    registry = make_registry(tmp_path, footsteps={"grass": ["a.ogg"]})
    assert registry.resolve_footstep("GRASS") == "a.ogg"


def test_resolve_footstep_unknown_tiletype_returns_none(tmp_path):
    registry = make_registry(tmp_path, footsteps={"grass": ["a.ogg"]})
    assert registry.resolve_footstep("lava") is None


def test_resolve_footstep_with_seeded_rng_is_deterministic(tmp_path):
    registry = make_registry(tmp_path, footsteps={"grass": ["a.ogg", "b.ogg", "c.ogg"]})
    result1 = registry.resolve_footstep("grass", rng=random.Random(42))
    result2 = registry.resolve_footstep("grass", rng=random.Random(42))
    assert result1 == result2


def test_resolve_weapon_fire_returns_one_of_the_candidates(tmp_path):
    registry = make_registry(tmp_path, weapons={"grenner_p9": {"fire": ["x.ogg", "y.ogg"]}})
    result = registry.resolve_weapon_fire("grenner_p9")
    assert result in {"x.ogg", "y.ogg"}


def test_resolve_weapon_fire_unknown_weapon_returns_none(tmp_path):
    registry = make_registry(tmp_path, weapons={"grenner_p9": {"fire": ["x.ogg"]}})
    assert registry.resolve_weapon_fire("nonexistent_weapon") is None


def test_resolve_weapon_fire_weapon_with_no_fire_key_returns_none(tmp_path):
    registry = make_registry(tmp_path, weapons={"melee_knife": {}})
    assert registry.resolve_weapon_fire("melee_knife") is None


def test_missing_registry_files_produce_empty_but_working_registry(tmp_path):
    registry = SoundRegistry(
        footsteps_path=tmp_path / "nope.json", weapons_path=tmp_path / "nope2.json"
    )
    assert registry.resolve_footstep("grass") is None
    assert registry.resolve_weapon_fire("grenner_p9") is None


def test_real_content_files_load_and_resolve_grass_and_grenner_p9():
    """Integration check against the actual committed content files."""
    registry = SoundRegistry()
    assert registry.resolve_footstep("grass") is not None
    assert registry.resolve_footstep("concrete") is not None
    assert registry.resolve_footstep("hardwood") is not None
    assert registry.resolve_weapon_fire("grenner_p9") is not None
