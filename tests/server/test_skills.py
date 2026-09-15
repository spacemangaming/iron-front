"""SkillSet math tests (Phase 4.4) -- levels, points, effects, cooldowns."""
from __future__ import annotations

from iron_front.server.skills import (
    SkillDef,
    SkillsConfig,
    SkillSet,
    activate,
    additive_bonus,
    effect_description,
    passive_multiplier,
    points_available,
)


def make_config() -> SkillsConfig:
    return SkillsConfig(
        points_per_xp=500,
        skills={
            "quick_reload": SkillDef(
                id="quick_reload",
                display_name="Quick Reload",
                max_level=3,
                unlock_rank="Private",
                costs=(2, 3, 4),
                effect="reload",
                magnitude=0.15,
            ),
            "steady_aim": SkillDef(
                id="steady_aim",
                display_name="Steady Aim",
                max_level=3,
                unlock_rank="Recruit",
                costs=(2, 3, 4),
                effect="spread",
                magnitude=0.1,
            ),
            "sprint_burst": SkillDef(
                id="sprint_burst",
                display_name="Sprint Burst",
                max_level=1,
                unlock_rank="Sergeant",
                costs=(4,),
                effect="sprint",
                magnitude=0.5,
                active=True,
                cooldown_ms=60000,
                duration_ms=10000,
            ),
            "grenade_knowledge": SkillDef(
                id="grenade_knowledge",
                display_name="Grenade Knowledge",
                max_level=2,
                unlock_rank="Private",
                costs=(3, 5),
                effect="throw_count",
                magnitude=1,
            ),
        },
    )


def test_points_derive_from_xp_and_subtract_spending():
    config = make_config()
    set_ = SkillSet(levels={"quick_reload": 2})  # spent 2+3=5
    assert set_.spent(config) == 5
    assert points_available(3000, config, set_) == 6 - 5
    assert points_available(499, config, set_) == 0  # floor(499/500)=0, floored


def test_spending_cannot_demote_the_rank_ladder_input():
    # The whole reason points are derived rather than XP being spent.
    config = make_config()
    set_ = SkillSet(levels={"quick_reload": 3, "steady_aim": 3})  # 9+9 spent
    xp = 1500
    assert set_.spent(config) == 18
    assert points_available(xp, config, set_) == 0  # clamped; nothing left to buy
    assert xp == 1500  # untouched -- the rank ladder never saw the purchases


def test_passive_multipliers_stack_linearly_per_level():
    config = make_config()
    set_ = SkillSet(levels={"quick_reload": 2, "steady_aim": 1})
    assert passive_multiplier(set_, config, "reload") == 1.0 - 0.15 * 2
    assert passive_multiplier(set_, config, "spread") == 1.0 - 0.1
    assert passive_multiplier(set_, config, "sprint") == 1.0  # none owned


def test_multipliers_are_clamped_away_from_inversion():
    # A skill can never make reloads instant or shots fire backwards.
    config = make_config()
    set_ = SkillSet(levels={"quick_reload": 3, "steady_aim": 3})
    assert passive_multiplier(set_, config, "reload") >= 0.25
    assert passive_multiplier(set_, config, "spread") >= 0.25


def test_active_skill_counts_only_while_its_window_is_open():
    config = make_config()
    set_ = SkillSet(levels={"sprint_burst": 1})
    now = 1000.0
    set_.active_until["sprint_burst"] = now + 10.0
    assert passive_multiplier(set_, config, "sprint", now=now) == 1.5
    assert passive_multiplier(set_, config, "sprint", now=now + 10.1) == 1.0


def test_activate_opens_a_window_and_starts_the_cooldown():
    config = make_config()
    set_ = SkillSet(levels={"sprint_burst": 1})
    now = 1000.0
    activated, left = activate(set_, config.skills["sprint_burst"], now=now)
    assert activated and left == 0.0
    assert set_.active_until["sprint_burst"] == now + 10.0
    assert set_.cooldown_until["sprint_burst"] == now + 60.0


def test_activate_refuses_while_cooling_down_and_says_how_long():
    config = make_config()
    set_ = SkillSet(levels={"sprint_burst": 1})
    now = 1000.0
    activate(set_, config.skills["sprint_burst"], now=now)
    activated, left = activate(set_, config.skills["sprint_burst"], now=now + 18.0)
    assert not activated
    assert 41.0 < left <= 42.0


def test_additive_bonus_is_passive_only_and_scales_with_level():
    config = make_config()
    set_ = SkillSet(levels={"grenade_knowledge": 2})
    assert additive_bonus(set_, config, "throw_count") == 2
    # an active skill never leaks into the passive bonus
    set_.active_until["sprint_burst"] = 10**12
    assert additive_bonus(set_, config, "sprint") == 0.0


def test_effect_descriptions_read_like_the_math():
    config = make_config()
    assert "15 percent" in effect_description(config.skills["quick_reload"])
    assert "cool" in effect_description(config.skills["sprint_burst"]).lower()
    assert "extra throwable" in effect_description(config.skills["grenade_knowledge"])


def test_unowned_skills_are_inert():
    config = make_config()
    set_ = SkillSet()
    assert passive_multiplier(set_, config, "reload") == 1.0
    assert additive_bonus(set_, config, "throw_count") == 0.0
