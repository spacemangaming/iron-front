"""skills.json validation + shipped-content tests (Phase 4.4)."""
from __future__ import annotations

from iron_front.common.ranks import Rank, RankLadder
from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_skills_data,
)

LADDER = RankLadder([Rank("Recruit", 0), Rank("Private", 500), Rank("Sergeant", 3000)])


def good_spec() -> dict:
    return {
        "points_per_xp": 500,
        "skills": {
            "quick_reload": {
                "display_name": "Quick Reload",
                "max_level": 2,
                "unlock_rank": "Private",
                "cost": [2, 3],
                "effect": "reload",
                "magnitude": 0.15,
            }
        },
    }


def test_valid_spec_passes():
    assert validate_skills_data(good_spec(), LADDER) == []


def test_unknown_top_level_keys_are_rejected():
    data = good_spec()
    data["discounts"] = True
    assert any("unknown key" in e for e in validate_skills_data(data, LADDER))


def test_points_per_xp_must_be_positive():
    data = good_spec()
    data["points_per_xp"] = 0
    assert any("points_per_xp" in e for e in validate_skills_data(data, LADDER))


def test_cost_length_must_match_max_level():
    data = good_spec()
    data["skills"]["quick_reload"]["cost"] = [2]
    assert any("one entry per level" in e for e in validate_skills_data(data, LADDER))


def test_unlock_rank_must_exist_on_the_ladder():
    data = good_spec()
    data["skills"]["quick_reload"]["unlock_rank"] = "Admiral"
    assert any("not on the rank ladder" in e for e in validate_skills_data(data, LADDER))


def test_unknown_effect_is_rejected():
    data = good_spec()
    data["skills"]["quick_reload"]["effect"] = "double_jump"
    assert any("unknown effect 'double_jump'" in e for e in validate_skills_data(data, LADDER))


def test_reduction_magnitudes_must_stay_below_one():
    data = good_spec()
    data["skills"]["quick_reload"]["magnitude"] = 1.0
    assert any("between 0 and 1" in e for e in validate_skills_data(data, LADDER))


def test_active_skills_need_cooldown_duration_and_eligible_effect():
    data = good_spec()
    skill = data["skills"]["quick_reload"]
    skill["active"] = True
    errors = validate_skills_data(data, LADDER)
    assert any("can't be an active skill" in e for e in errors)
    assert any("cooldown_ms" in e for e in errors)
    assert any("duration_ms" in e for e in errors)


def test_duplicate_display_names_are_rejected():
    data = good_spec()
    data["skills"]["alias"] = dict(data["skills"]["quick_reload"])
    assert any("duplicate display name" in e for e in validate_skills_data(data, LADDER))


def test_shipped_skills_load():
    registry = ContentRegistry.load()
    assert registry.skills is not None
    assert registry.skills.points_per_xp >= 1
    assert "sprint_burst" in registry.skills.skills
    burst = registry.skills.skills["sprint_burst"]
    assert burst.active and burst.cooldown_ms > 0 and burst.duration_ms > 0
    for skill in registry.skills.skills.values():
        assert len(skill.costs) == skill.max_level


def test_missing_skills_file_leaves_the_tree_off(tmp_path):
    import shutil

    from iron_front.server.content.loader import DEFAULT_CONTENT_DIR

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    (content_dir / "skills.json").unlink()
    registry = ContentRegistry.load(content_dir)
    assert registry.skills is None


def test_a_bad_skills_file_fails_strict_load(tmp_path):
    import shutil

    from iron_front.server.content.loader import DEFAULT_CONTENT_DIR

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    (content_dir / "skills.json").write_text('{"skills": {}}')  # no points_per_xp
    try:
        ContentRegistry.load(content_dir)
    except ContentError as exc:
        assert any("points_per_xp" in str(e) for e in exc.errors)
    else:
        raise AssertionError("strict load should have raised")
