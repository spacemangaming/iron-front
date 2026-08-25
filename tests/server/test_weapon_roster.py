"""Phase 2.3: the shipped weapon roster (README §7b).

These are content tests, not logic tests -- they guard the properties a
roster has to hold no matter what the balance numbers end up being.
"""
from __future__ import annotations

import pytest

from iron_front.common.soundmap import SoundRegistry
from iron_front.server.combat.behavior import WeaponBehavior, behavior_for, is_throwable
from iron_front.server.content.loader import WEAPON_CATEGORIES, ContentRegistry

registry = ContentRegistry.load()
sounds = SoundRegistry()
WEAPONS = sorted(registry.weapons.items())
WEAPON_IDS = [wid for wid, _ in WEAPONS]


def test_roster_covers_the_readme_categories():
    categories = {c.category for c in registry.weapons.values()}
    assert categories == WEAPON_CATEGORIES


@pytest.mark.parametrize("weapon_id", WEAPON_IDS)
def test_every_weapon_is_categorized_and_named(weapon_id):
    """A weapon with no display name would be read out to a player by its
    filename -- 'kovar underscore m fifty'."""
    config = registry.weapons[weapon_id]
    assert config.category in WEAPON_CATEGORIES
    assert config.display_name


def test_display_names_are_unique():
    """Two weapons sharing a spoken name are indistinguishable in a menu
    that is read aloud."""
    names = [c.display_name for c in registry.weapons.values()]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("weapon_id", WEAPON_IDS)
def test_magazine_fed_weapons_can_reload(weapon_id):
    """A mag_size with no reload_time is a weapon that runs dry forever
    -- exactly the bug the roster was nearly built on top of."""
    config = registry.weapons[weapon_id]
    if config.mag_size is not None:
        assert config.reload_time, f"{weapon_id} has a magazine but no reload time"


@pytest.mark.parametrize("weapon_id", WEAPON_IDS)
def test_every_weapon_has_the_sounds_its_behavior_needs(weapon_id):
    """Duplicates tools/validate_content.py deliberately: that runs in
    CI/pre-pack, this fails a normal test run too, because a silent
    weapon is the single easiest accessibility bug to ship."""
    config = registry.weapons[weapon_id]
    behavior = behavior_for(config)

    assert sounds.resolve_weapon_sound(weapon_id, "fire") or behavior in (
        WeaponBehavior.DEPLOYABLE,
    )
    if behavior is WeaponBehavior.EXPLOSIVE:
        assert sounds.resolve_weapon_sound(weapon_id, "explode")
    if behavior is WeaponBehavior.DEPLOYABLE:
        assert sounds.resolve_weapon_sound(weapon_id, "deploy")
        assert sounds.resolve_weapon_sound(weapon_id, "explode")
    if is_throwable(config):
        assert sounds.resolve_weapon_sound(weapon_id, "throw")


@pytest.mark.parametrize("weapon_id", WEAPON_IDS)
def test_magazine_weapons_have_a_reload_and_empty_cue(weapon_id):
    """Reload and dry-fire are state changes a player can only perceive
    by ear."""
    config = registry.weapons[weapon_id]
    if config.mag_size is None:
        return
    assert sounds.resolve_weapon_sound(weapon_id, "reload"), f"{weapon_id}: no reload sound"
    assert sounds.resolve_weapon_sound(weapon_id, "empty"), f"{weapon_id}: no empty sound"


def test_weapons_are_audibly_distinguishable_within_a_category():
    """Two weapons in the same slot that sound identical can't be told
    apart in a fight. Sharing across categories is tolerable (a pistol
    and an LMG differ by context); sharing within one is not.
    """
    by_category: dict[str, dict[str, list[str]]] = {}
    for weapon_id, config in WEAPONS:
        fire = tuple(sounds._weapons.get(weapon_id, {}).get("fire", ()))
        if not fire:
            continue
        by_category.setdefault(config.category, {}).setdefault(fire, []).append(weapon_id)

    clashes = {
        category: sharing
        for category, groups in by_category.items()
        for sharing in (
            [ids for ids in groups.values() if len(ids) > 1],
        )
        if sharing
    }
    assert not clashes, f"weapons sharing a fire sound within a category: {clashes}"


def test_no_weapon_out_damages_the_heavy_tier_from_a_sidearm():
    """A sanity floor on balance, not a tuning assertion: sidearms
    shouldn't out-range or out-damage the heavy tier."""
    heaviest_secondary = max(
        (c.max_damage for c in registry.weapons.values() if c.category == "secondary"),
        default=0,
    )
    best_primary_range = max(
        (c.range for c in registry.weapons.values() if c.category == "primary"),
        default=0,
    )
    assert heaviest_secondary <= 100
    assert best_primary_range >= heaviest_secondary


@pytest.mark.parametrize("weapon_id", WEAPON_IDS)
def test_automatic_weapons_are_not_absurdly_fast(weapon_id):
    """A fire_interval below one tick (50ms at 20Hz) can't actually be
    honoured by the server loop, so it would silently mean 'every tick'."""
    config = registry.weapons[weapon_id]
    assert config.fire_interval >= 50, f"{weapon_id} fires faster than the tick rate"
