"""Weapon editor core (Phase 6.5): the draft validator binds to the
server's own content gate, the sound picker searches a live index, and
the sandbox test-fire derives balancer numbers in speech-friendly text."""

from iron_front.common.data_editor import (
    archive_index,
    sound_candidates,
    validate_draft,
)
from iron_front.common.data_editor import (
    test_fire_report as fire_report,
)

P9 = {
    "bullet": True,
    "behavior": "hitscan",
    "category": "secondary",
    "fire_interval": 250,
    "auto": False,
    "range": 30,
    "min_damage": 14,
    "max_damage": 22,
    "spread": 3,
    "mag_size": 15,
    "reload_time": 1800,
    "display_name": "Grenner P9",
}


def test_validate_draft_uses_the_server_content_gate():
    assert validate_draft("grenner_p9", P9) == []
    bad = {**P9, "max_damage": 1}  # below min_damage
    problems = validate_draft("grenner_p9", bad)
    assert problems and "max_damage" in problems[0]


def test_sound_candidates_search_is_case_insensitive_and_capped():
    index = ["weapons/Grenner_P9_fire.ogg", "weapons/berkel_ar15_fire.ogg", "ui/menu_open.ogg"]
    assert sound_candidates("grenner", index) == ["weapons/Grenner_P9_fire.ogg"]
    assert sound_candidates("FIRE", index) == [
        "weapons/Grenner_P9_fire.ogg",
        "weapons/berkel_ar15_fire.ogg",
    ]
    assert sound_candidates("", index) == []
    assert len(sound_candidates("o", ["ao", "bo", "co", "do"], limit=2)) == 2


def test_archive_index_prefers_the_sealed_pack(tmp_path):
    (tmp_path / "raw.ogg").write_bytes(b"x")
    assert archive_index(["pack_entry.ogg"], tmp_path) == ["pack_entry.ogg"]
    assert archive_index(None, tmp_path) == ["raw.ogg"]
    assert archive_index(None, None) == []


def test_test_fire_report_speaks_the_balancer_numbers():
    report = fire_report(P9, target_hp=100, target_range=10)
    # damage at 10m of a 30m range with 22->14 falloff: 22 - 8*(1/3) = 19.33
    assert "19.3 damage" in report
    assert "6 shots" in report  # ceil(100 / 19.33)
    assert "rounds per minute" in report
    assert "no reload needed" in report  # 6 shots fit the 15-round mag


def test_test_fire_report_includes_a_reload_when_the_mag_runs_dry():
    report = fire_report(P9, target_hp=10000, target_range=0)  # point blank: 22 dmg
    assert "reload" in report and "then" in report


def test_test_fire_report_out_of_range():
    # falloff clamps at min_damage, so only a zero-minimum weapon truly
    # runs out of range
    fading = {**P9, "min_damage": 0}
    report = fire_report(fading, target_hp=100, target_range=500)
    assert "out of effective range" in report


def test_test_fire_report_survives_incomplete_stats():
    assert "Cannot test fire" in fire_report({"display_name": "junk"})


def test_full_auto_and_defaults_are_spoken():
    doc = {**P9, "auto": True, "mag_size": None, "reload_time": None, "display_name": None}
    report = fire_report(doc)
    assert "full auto" in report
    assert "Grenner P9" not in report  # no display name -> not spoken
    assert "no reload needed" not in report  # infinite mag -> no mag sentence
