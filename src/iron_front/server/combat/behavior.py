"""Weapon behavior classes (Phase 2.2, README §7).

README §7 asks for "a small number of weapon behavior classes that config
entries select and parameterize -- avoid one bespoke class per weapon".
This module is that selection layer: it names the classes and works out
which one a config wants.

ZHA has no such field -- its grenade/mine/timebomb behavior lives in
hardcoded entity classes (grenade.py hardcodes a 2000ms fuse, 30-unit
throw distance and 40-110 damage), so its JSONs only ever describe guns
and melee. Iron Front makes the class an explicit, validated config
field so a new explosive is a data change, and infers it for configs
that predate the field (ZHA's own files still load, per plan 2.1).
"""
from __future__ import annotations

from enum import StrEnum

from iron_front.server.combat.weapon import WeaponConfig


class WeaponBehavior(StrEnum):
    HITSCAN = "hitscan"
    """Instant resolution along the facing cone (rifles, pistols, SMGs)."""

    PROJECTILE = "projectile"
    """Travels at a finite speed and damages the first thing it hits."""

    EXPLOSIVE = "explosive"
    """Travels, then detonates -- on impact, at end of range, or on a
    fuse -- dealing area damage with distance falloff."""

    MELEE = "melee"
    """Instant, very short range. Resolved like hitscan; separated so
    content, sound and (later) animation can treat it differently."""

    DEPLOYABLE = "deployable"
    """Placed in the world and left there: mines, claymores, shields,
    resupply crates."""


def behavior_for(config: WeaponConfig) -> WeaponBehavior:
    """The behavior class a config selects.

    An explicit `behavior` field always wins. Without one, the class is
    inferred from the ZHA-era fields: `bullet: true` means a gun,
    anything else is melee (ZHA's knives/swords/fists are all
    `bullet: false`). Inference never yields EXPLOSIVE or DEPLOYABLE --
    those need parameters (blast radius, arm time) that only exist on
    configs authored for this schema, so they must be declared.
    """
    if config.behavior is not None:
        return WeaponBehavior(config.behavior)
    return WeaponBehavior.HITSCAN if config.bullet else WeaponBehavior.MELEE


def is_throwable(config: WeaponConfig) -> bool:
    """Whether this weapon has an alternate thrown mode (ZHA's knives and
    swords carry `thrown` stats alongside their melee stats)."""
    return config.thrown is not None


def is_guided(config: WeaponConfig) -> bool:
    """Whether this weapon's projectile locks onto and steers toward a
    target after launch (combat/projectile.py), rather than holding its
    launch heading."""
    return config.guided
