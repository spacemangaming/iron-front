"""JSON content registry with load-time validation (Phase 2.1, README §7).

Replaces the Phase 1 arrangement where the server loaded one hardcoded
weapon file directly. Content lives in content/ as data; this module is
the single place that reads it, validates it, and hands out typed
configs -- so a bad content file fails loudly at startup (or at
hot-reload, Phase 6.5) instead of surfacing as a silent gun mid-fight.

Validation is deliberately strict about *unknown* keys too: a typo like
"mag_sizee" would otherwise silently fall back to the default and only
show up as a weapon that never runs out of ammo.

ZHA's data_loader.py is the donor for the content/-directory layout; the
validation layer is new (ZHA trusts its own JSON).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from iron_front.common.mapformat import MapData, parse_map_file
from iron_front.common.ranks import Rank, RankLadder
from iron_front.server.combat.weapon import WeaponConfig, weapon_config_from_dict
from iron_front.server.skills import EFFECTS, SkillDef, SkillsConfig
from iron_front.server.staff import RolesConfig, role_from_json
from iron_front.server.vehicle import VehicleConfig, vehicle_config_from_dict

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CONTENT_DIR = REPO_ROOT / "content"

CONSUMABLE_CATEGORIES = frozenset({"throwable", "deployable"})
"""Inventory-backed weapon categories (Phase 4.2): firing one spends a
counted item. Guns stay magazine-ammo only -- ZHA's donor inventory counted
potions and grenades, never the rifles, and that split kept its menus
readable."""

_REQUIRED_WEAPON_FIELDS: dict[str, type | tuple[type, ...]] = {
    "bullet": bool,
    "fire_interval": (int, float),
    "auto": bool,
    "range": (int, float),
    "min_damage": (int, float),
    "max_damage": (int, float),
    "spread": (int, float),
}
_OPTIONAL_WEAPON_FIELDS: dict[str, type | tuple[type, ...]] = {
    "mag_size": int,
    "ammo_type": str,
    "reload_time": (int, float),
    "npc_priority": int,
    "bulletfall_min": int,
    "bulletfall_max": int,
    "thrown": dict,
    "behavior": str,
    "category": str,
    "projectile_speed": (int, float),
    "blast_radius": (int, float),
    "fuse_time": (int, float),
    "arm_time": (int, float),
    "trigger_radius": (int, float),
    "deployable_kind": str,
    "cover_radius": (int, float),
    "uses": int,
    "stun_time": (int, float),
    "smoke_radius": (int, float),
    "smoke_duration": (int, float),
    "lifetime": (int, float),
    "guided": bool,
    "turn_rate": (int, float),
    "display_name": str,
    # ZHA spells the display-name override `weapon_key` (its S_WModel66.json
    # carries "S&WModel66", a name no filename can hold). Accepted so its
    # files keep loading verbatim; our own content uses `display_name`.
    "weapon_key": str,
}
_KNOWN_WEAPON_FIELDS = set(_REQUIRED_WEAPON_FIELDS) | set(_OPTIONAL_WEAPON_FIELDS)

_THROWN_FIELDS: dict[str, type | tuple[type, ...]] = {
    "range": (int, float),
    "min_damage": (int, float),
    "max_damage": (int, float),
    "spread": (int, float),
    "speedtime": (int, float),
}
"""Stats a weapon uses when thrown rather than swung/fired (ZHA's melee
weapons carry these). The behavior itself is Phase 2.2 -- validating the
shape now keeps authored content honest until then."""


class ContentError(Exception):
    """One or more content files failed validation. Carries every problem
    found, not just the first -- fixing content one error per run is
    miserable."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("\n".join(errors) if errors else "content validation failed")


def _type_name(expected: type | tuple[type, ...]) -> str:
    if isinstance(expected, tuple):
        return " or ".join(t.__name__ for t in expected)
    return expected.__name__


def _type_ok(value: object, expected: type | tuple[type, ...]) -> bool:
    # bool is a subclass of int, so a plain isinstance check would accept
    # `"range": true`. Only fields declared as bool may be bools.
    if isinstance(value, bool):
        return expected is bool
    return isinstance(value, expected)


def validate_weapon_data(data: object, weapon_id: str) -> list[str]:
    """Every problem with one weapon config, as human-readable strings.
    An empty list means valid."""
    where = f"weapon '{weapon_id}'"
    if not isinstance(data, dict):
        return [f"{where}: expected a JSON object, got {type(data).__name__}"]

    errors: list[str] = []

    for key in sorted(set(data) - _KNOWN_WEAPON_FIELDS):
        errors.append(f"{where}: unknown field '{key}'")

    for key, expected in _REQUIRED_WEAPON_FIELDS.items():
        if key not in data:
            errors.append(f"{where}: missing required field '{key}'")
        elif not _type_ok(data[key], expected):
            errors.append(f"{where}: field '{key}' must be {_type_name(expected)}")

    for key, expected in _OPTIONAL_WEAPON_FIELDS.items():
        value = data.get(key)
        if value is not None and not _type_ok(value, expected):
            errors.append(f"{where}: field '{key}' must be {_type_name(expected)} or null")

    if errors:
        # The range checks below assume the types are already sound.
        return errors

    if data["fire_interval"] <= 0:
        errors.append(f"{where}: fire_interval must be > 0 (milliseconds between shots)")
    if data["range"] <= 0:
        errors.append(f"{where}: range must be > 0")
    if data["min_damage"] < 0:
        errors.append(f"{where}: min_damage must be >= 0")
    if data["max_damage"] < data["min_damage"]:
        errors.append(f"{where}: max_damage ({data['max_damage']}) is below min_damage")
    if not 0 <= data["spread"] <= 180:
        errors.append(f"{where}: spread must be between 0 and 180 degrees")

    mag_size = data.get("mag_size")
    if mag_size is not None:
        if mag_size <= 0:
            errors.append(f"{where}: mag_size must be > 0, or null for infinite ammo")
        if data.get("reload_time") is None:
            errors.append(f"{where}: mag_size is set but reload_time is missing")
    if data.get("reload_time") is not None and data["reload_time"] < 0:
        errors.append(f"{where}: reload_time must be >= 0")

    bulletfall_min = data.get("bulletfall_min")
    bulletfall_max = data.get("bulletfall_max")
    if (
        bulletfall_min is not None
        and bulletfall_max is not None
        and bulletfall_max < bulletfall_min
    ):
        errors.append(f"{where}: bulletfall_max is below bulletfall_min")

    errors.extend(_validate_behavior(data, where))

    if data.get("display_name") is not None and data.get("weapon_key") is not None:
        errors.append(f"{where}: set display_name or weapon_key, not both")

    if data.get("thrown") is not None:
        errors.extend(_validate_thrown(data["thrown"], where))

    return errors


DEPLOYABLE_KINDS = frozenset({"mine", "cover", "resupply"})

_POSITIVE_BEHAVIOR_FIELDS = (
    "cover_radius",
    "uses",
    "stun_time",
    "smoke_radius",
    "smoke_duration",
    "projectile_speed",
    "blast_radius",
    "fuse_time",
    "arm_time",
    "trigger_radius",
    "lifetime",
    "turn_rate",
)


WEAPON_CATEGORIES = frozenset(
    {"primary", "secondary", "heavy", "melee", "throwable", "deployable"}
)


def _validate_behavior(data: dict, where: str) -> list[str]:
    """Behavior class + its parameters (Phase 2.2).

    Imported lazily: behavior.py imports WeaponConfig from combat.weapon,
    which this module already imports, and a top-level import here would
    close that cycle.
    """
    from iron_front.server.combat.behavior import WeaponBehavior

    errors: list[str] = []
    category = data.get("category")
    if category is not None and category not in WEAPON_CATEGORIES:
        known = ", ".join(sorted(WEAPON_CATEGORIES))
        errors.append(f"{where}: unknown category '{category}' (known: {known})")

    behavior = data.get("behavior")
    if behavior is not None and behavior not in set(WeaponBehavior):
        known = ", ".join(b.value for b in WeaponBehavior)
        errors.append(f"{where}: unknown behavior '{behavior}' (known: {known})")

    for key in _POSITIVE_BEHAVIOR_FIELDS:
        value = data.get(key)
        if value is not None and value <= 0:
            errors.append(f"{where}: {key} must be > 0")

    if errors:
        return errors

    if behavior == WeaponBehavior.EXPLOSIVE and data.get("blast_radius") is None:
        errors.append(f"{where}: explosive weapons need a blast_radius")
    kind = data.get("deployable_kind")
    if kind is not None and kind not in DEPLOYABLE_KINDS:
        known = ", ".join(sorted(DEPLOYABLE_KINDS))
        errors.append(f"{where}: unknown deployable_kind '{kind}' (known: {known})")
    elif behavior == WeaponBehavior.DEPLOYABLE:
        if kind in (None, "mine") and data.get("trigger_radius") is None:
            errors.append(f"{where}: proximity-triggered deployables need a trigger_radius")
        if kind == "cover" and data.get("cover_radius") is None:
            errors.append(f"{where}: cover deployables need a cover_radius")
    if kind is not None and data.get("behavior") != "deployable":
        errors.append(f"{where}: deployable_kind is only meaningful on a deployable")
    if (data.get("smoke_radius") is None) != (data.get("smoke_duration") is None):
        errors.append(f"{where}: smoke_radius and smoke_duration must be set together")

    if data.get("fuse_time") is not None and data.get("blast_radius") is None:
        errors.append(f"{where}: fuse_time is set but the weapon has no blast_radius")

    if data.get("guided") and data.get("turn_rate") is None:
        errors.append(f"{where}: guided weapons need a turn_rate")
    if data.get("turn_rate") is not None and not data.get("guided"):
        errors.append(f"{where}: turn_rate is set but guided is not true")

    return errors


def _validate_thrown(thrown: dict, where: str) -> list[str]:
    errors: list[str] = []
    for key in sorted(set(thrown) - set(_THROWN_FIELDS)):
        errors.append(f"{where}: unknown field 'thrown.{key}'")
    for key, expected in _THROWN_FIELDS.items():
        value = thrown.get(key)
        if value is None:
            continue
        if not _type_ok(value, expected):
            errors.append(f"{where}: field 'thrown.{key}' must be {_type_name(expected)}")
    if errors:
        return errors

    if thrown.get("range") is not None and thrown["range"] <= 0:
        errors.append(f"{where}: thrown.range must be > 0")
    if thrown.get("min_damage") is not None and thrown["min_damage"] < 0:
        errors.append(f"{where}: thrown.min_damage must be >= 0")
    if (
        thrown.get("min_damage") is not None
        and thrown.get("max_damage") is not None
        and thrown["max_damage"] < thrown["min_damage"]
    ):
        errors.append(f"{where}: thrown.max_damage is below thrown.min_damage")
    if thrown.get("spread") is not None and not 0 <= thrown["spread"] <= 180:
        errors.append(f"{where}: thrown.spread must be between 0 and 180 degrees")
    return errors


_REQUIRED_VEHICLE_FIELDS: dict[str, type | tuple[type, ...]] = {
    "display_name": str,
    "speed": (int, float),
    "turn_rate": (int, float),
    "hp": (int, float),
    "seats": list,
}
_OPTIONAL_VEHICLE_FIELDS: dict[str, type | tuple[type, ...]] = {
    "mounted_weapon_id": str,
    "weapon_seat": str,
    "turreted": bool,
    "terrain": str,
    "fixed_wing": bool,
    "min_altitude": (int, float),
    "max_altitude": (int, float),
    "climb_rate": (int, float),
}
_KNOWN_VEHICLE_FIELDS = set(_REQUIRED_VEHICLE_FIELDS) | set(_OPTIONAL_VEHICLE_FIELDS)

VEHICLE_TERRAINS = frozenset({"ground", "water", "air"})
_AIR_ONLY_FIELDS = ("min_altitude", "max_altitude", "climb_rate")

# --- ranks (Phase 4.1) ------------------------------------------------------

_REQUIRED_RANK_ENTRY_FIELDS: dict[str, type | tuple[type, ...]] = {
    "name": str,
    "xp": int,
}
_KNOWN_RANK_ENTRY_FIELDS = set(_REQUIRED_RANK_ENTRY_FIELDS)
_KNOWN_RANKS_FIELDS = {"kill_xp", "ranks"}


def validate_vehicle_data(
    data: object, vehicle_id: str, known_weapons: set[str] = frozenset()
) -> list[str]:
    """Every problem with one vehicle config, as human-readable strings.
    An empty list means valid. `known_weapons` cross-checks
    mounted_weapon_id against the already-loaded weapon roster (a vehicle
    "reuses the weapon system," README §7c -- a typo'd id would otherwise
    silently mean the mounted gun never fires, discovered mid-fight)."""
    where = f"vehicle '{vehicle_id}'"
    if not isinstance(data, dict):
        return [f"{where}: expected a JSON object, got {type(data).__name__}"]

    errors: list[str] = []

    for key in sorted(set(data) - _KNOWN_VEHICLE_FIELDS):
        errors.append(f"{where}: unknown field '{key}'")

    for key, expected in _REQUIRED_VEHICLE_FIELDS.items():
        if key not in data:
            errors.append(f"{where}: missing required field '{key}'")
        elif not _type_ok(data[key], expected):
            errors.append(f"{where}: field '{key}' must be {_type_name(expected)}")

    for key, expected in _OPTIONAL_VEHICLE_FIELDS.items():
        value = data.get(key)
        if value is not None and not _type_ok(value, expected):
            errors.append(f"{where}: field '{key}' must be {_type_name(expected)} or null")

    if errors:
        return errors

    if data["speed"] <= 0:
        errors.append(f"{where}: speed must be > 0")
    if data["turn_rate"] <= 0:
        errors.append(f"{where}: turn_rate must be > 0")
    if data["hp"] <= 0:
        errors.append(f"{where}: hp must be > 0")
    seats = data["seats"]
    if not seats or not all(isinstance(s, str) for s in seats):
        errors.append(f"{where}: seats must be a non-empty list of strings")
        return errors

    mounted_weapon_id = data.get("mounted_weapon_id")
    weapon_seat = data.get("weapon_seat")
    if mounted_weapon_id is not None and weapon_seat is None:
        errors.append(f"{where}: mounted_weapon_id is set but weapon_seat is missing")
    if weapon_seat is not None and mounted_weapon_id is None:
        errors.append(f"{where}: weapon_seat is set but mounted_weapon_id is missing")
    if weapon_seat is not None and weapon_seat not in seats:
        errors.append(f"{where}: weapon_seat '{weapon_seat}' is not one of seats {seats}")
    if mounted_weapon_id is not None and mounted_weapon_id not in known_weapons:
        known = ", ".join(sorted(known_weapons)) or "none loaded"
        errors.append(f"{where}: unknown mounted_weapon_id '{mounted_weapon_id}' (known: {known})")
    if data.get("turreted") and mounted_weapon_id is None:
        errors.append(f"{where}: turreted is set but the vehicle has no mounted_weapon_id")

    terrain = data.get("terrain")
    if terrain is not None and terrain not in VEHICLE_TERRAINS:
        known = ", ".join(sorted(VEHICLE_TERRAINS))
        errors.append(f"{where}: unknown terrain '{terrain}' (known: {known})")

    is_air = terrain == "air"
    # Air-only fields must not leak onto surface vehicles (a tank with a
    # ceiling is a config error, not a flavor choice), and an air vehicle
    # without them can't climb at all -- silent in operation, so caught
    # here instead.
    for key in _AIR_ONLY_FIELDS:
        if data.get(key) is not None and not is_air:
            errors.append(f"{where}: {key} is only meaningful on a terrain 'air' vehicle")
    if is_air:
        for key in _AIR_ONLY_FIELDS:
            if data.get(key) is None:
                errors.append(f"{where}: terrain 'air' requires {key}")
        min_altitude = data.get("min_altitude")
        max_altitude = data.get("max_altitude")
        climb_rate = data.get("climb_rate")
        if min_altitude is not None and min_altitude <= 0:
            errors.append(f"{where}: min_altitude must be > 0 (the wheels-off line)")
        if min_altitude is not None and max_altitude is not None and max_altitude <= min_altitude:
            errors.append(
                f"{where}: max_altitude ({max_altitude}) must be above "
                f"min_altitude ({min_altitude})"
            )
        if climb_rate is not None and climb_rate <= 0:
            errors.append(f"{where}: climb_rate must be > 0")
    if data.get("fixed_wing") and not is_air:
        errors.append(f"{where}: fixed_wing is only meaningful on a terrain 'air' vehicle")

    return errors


def validate_ranks_data(data: object, where: str = "ranks.json") -> list[str]:
    """Every problem with the rank ladder file, as human-readable strings.

    The ladder is spoken to players on every promotion, so ordering
    problems are caught here rather than heard live ("Recruit" awarded at
    5,000 XP *after* "General" at 100 would be a promotion bug for
    exactly the players who grind past it).
    """
    if not isinstance(data, dict):
        return [f"{where}: expected a JSON object, got {type(data).__name__}"]

    errors: list[str] = []
    for key in sorted(set(data) - _KNOWN_RANKS_FIELDS):
        errors.append(f"{where}: unknown field '{key}'")

    ranks = data.get("ranks")
    if ranks is None:
        errors.append(f"{where}: missing required field 'ranks'")
        return errors
    if not isinstance(ranks, list) or not ranks:
        errors.append(f"{where}: 'ranks' must be a non-empty list")
        return errors

    names: set[str] = set()
    previous_xp: int | None = None
    for index, entry in enumerate(ranks):
        label = f"{where}: rank {index}"
        if not isinstance(entry, dict):
            errors.append(f"{label}: expected a JSON object, got {type(entry).__name__}")
            continue
        for key in sorted(set(entry) - _KNOWN_RANK_ENTRY_FIELDS):
            errors.append(f"{label}: unknown field '{key}'")
        for key, expected in _REQUIRED_RANK_ENTRY_FIELDS.items():
            value = entry.get(key)
            if value is None:
                errors.append(f"{label}: missing required field '{key}'")
            elif not _type_ok(value, expected):
                errors.append(f"{label}: field '{key}' must be {_type_name(expected)}")
        name = entry.get("name")
        xp = entry.get("xp")
        if isinstance(name, str) and name.strip():
            if name in names:
                errors.append(f"{where}: duplicate rank name '{name}'")
            names.add(name)
        elif isinstance(name, str):
            errors.append(f"{label}: name must not be empty")
        if isinstance(xp, int) and not isinstance(xp, bool) and xp < 0:
            errors.append(f"{label}: xp must be >= 0")
        if isinstance(xp, int) and not isinstance(xp, bool):
            if index == 0 and xp != 0:
                errors.append(f"{where}: the first rank must sit at xp 0 (got {xp})")
            if previous_xp is not None and xp <= previous_xp:
                errors.append(
                    f"{where}: rank '{name}' xp ({xp}) must be above the previous rank's "
                    f"({previous_xp})"
                )
            previous_xp = xp

    kill_xp = data.get("kill_xp")
    if kill_xp is not None and (not isinstance(kill_xp, int) or isinstance(kill_xp, bool)):
        errors.append(f"{where}: field 'kill_xp' must be int")
    elif isinstance(kill_xp, int) and kill_xp < 0:
        errors.append(f"{where}: kill_xp must be >= 0")

    return errors


@dataclass(frozen=True, slots=True)
class Loadout:
    """A named equipment preset (Phase 4.2).

    Per §6's progression decision this is convenience, not a store: the
    whole weapon roster is open to everyone, a loadout just bundles a
    kit so switching roles is one keypress instead of a menu walk.
    `weapons` is the kit in menu order -- the first entry is what
    spawning equips; `throws` seeds the consumable inventory."""

    display_name: str
    weapons: tuple[str, ...]
    throws: tuple[tuple[str, int], ...] = ()

    def starting_throw(self, item: str) -> int:
        return dict(self.throws).get(item, 0)


def validate_loadouts_data(
    data: object, weapons: dict[str, WeaponConfig], where: str = "loadouts.json"
) -> list[str]:
    if not isinstance(data, dict):
        return [f"{where}: expected an object mapping preset id -> preset"]
    errors: list[str] = []
    for preset_id, spec in data.items():
        if not isinstance(spec, dict):
            errors.append(f"{where}: preset '{preset_id}' must be an object")
            continue
        unknown = set(spec) - {"display_name", "weapons", "throws"}
        if unknown:
            errors.append(
                f"{where}: preset '{preset_id}' has unknown key(s): {', '.join(sorted(unknown))}"
            )
        display_name = spec.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            errors.append(f"{where}: preset '{preset_id}' needs a non-empty 'display_name'")

        kit = spec.get("weapons")
        if not isinstance(kit, list) or not kit:
            errors.append(f"{where}: preset '{preset_id}' needs a non-empty 'weapons' list")
        else:
            for weapon_id in kit:
                if not isinstance(weapon_id, str):
                    errors.append(f"{where}: preset '{preset_id}': weapon ids must be strings")
                elif weapon_id not in weapons:
                    errors.append(f"{where}: preset '{preset_id}': unknown weapon '{weapon_id}'")
            if len(set(kit)) != len(kit):
                errors.append(f"{where}: preset '{preset_id}' lists a weapon twice")

        throws = spec.get("throws")
        if throws is not None:
            if not isinstance(throws, dict):
                errors.append(f"{where}: preset '{preset_id}': 'throws' must be an object")
            else:
                for item, count in throws.items():
                    config = weapons.get(item) if isinstance(item, str) else None
                    if config is None:
                        errors.append(f"{where}: preset '{preset_id}': unknown weapon '{item}'")
                    elif config.category not in CONSUMABLE_CATEGORIES:
                        errors.append(
                            f"{where}: preset '{preset_id}': '{item}' is not a consumable "
                            f"(category '{config.category}') -- guns aren't counted items"
                        )
                    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                        errors.append(
                            f"{where}: preset '{preset_id}': throw count for '{item}' "
                            "must be a positive int"
                        )
    if isinstance(data, dict) and "default" not in data:
        errors.append(f"{where}: a preset named 'default' is required (spawn outfit)")
    return errors


@dataclass(frozen=True, slots=True)
class LootConfig:
    """content/loot.json: the periodic world-drop schedule (Phase 4.2).

    Shaped after ZHA's data/items/loot_table.json (interval + item pool
    with amount ranges), minus its probability weights -- every listed
    item drops equally often."""

    interval_ms: float
    max_live: int
    items: tuple[tuple[str, int, int], ...]  # (item, min, max)


def validate_loot_data(
    data: object, weapons: dict[str, WeaponConfig], where: str = "loot.json"
) -> list[str]:
    if not isinstance(data, dict):
        return [f"{where}: expected an object"]
    errors: list[str] = []
    unknown = set(data) - {"interval_ms", "max_live", "items"}
    if unknown:
        errors.append(f"{where}: unknown key(s): {', '.join(sorted(unknown))}")

    interval = data.get("interval_ms")
    if not _type_ok(interval, (int, float)) or interval <= 0:
        errors.append(f"{where}: field 'interval_ms' must be a positive number")

    max_live = data.get("max_live")
    if not isinstance(max_live, int) or isinstance(max_live, bool) or max_live < 1:
        errors.append(f"{where}: field 'max_live' must be a positive int")

    items = data.get("items")
    if not isinstance(items, list) or not items:
        errors.append(f"{where}: field 'items' must be a non-empty list")
        return errors
    for entry in items:
        if not isinstance(entry, dict):
            errors.append(f"{where}: each item entry must be an object")
            continue
        unknown_keys = set(entry) - {"item", "min", "max"}
        if unknown_keys:
            errors.append(
                f"{where}: item entry has unknown key(s): {', '.join(sorted(unknown_keys))}"
            )
        item = entry.get("item")
        config = weapons.get(item) if isinstance(item, str) else None
        if config is None:
            errors.append(f"{where}: unknown weapon '{item}'")
        elif config.category not in CONSUMABLE_CATEGORIES:
            errors.append(
                f"{where}: '{item}' is not a consumable (category '{config.category}') "
                "-- loot drops counted items, not guns"
            )
        low = entry.get("min")
        high = entry.get("max")
        if not isinstance(low, int) or isinstance(low, bool) or low < 1:
            errors.append(f"{where}: item '{item}': 'min' must be a positive int")
        if not isinstance(high, int) or isinstance(high, bool) or high < 1:
            errors.append(f"{where}: item '{item}': 'max' must be a positive int")
        elif (
            isinstance(low, int) and not isinstance(low, bool) and low >= 1 and high < low
        ):
            errors.append(f"{where}: item '{item}': max ({high}) must be >= min ({low})")
    return errors


@dataclass(frozen=True, slots=True)
class AttachmentDef:
    """One weapon attachment (Phase 4.5).

    Effects are declared as data and applied by the server's
    _apply_attachment_effects -- the donor's per-attachment
    attach_to_weapon() overrides become rows in a table. Costs are
    skill points (4.4's budget): the roster stays open per §6, so what
    you craft for is personalization, priced in the one currency the
    progression system already mints."""

    id: str
    display_name: str
    categories: tuple[str, ...]
    """Weapon categories this fits (empty = fits any)."""
    weapons: tuple[str, ...]
    """Explicit weapon-id allowlist, overriding categories when
    non-empty (the choke tube fits exactly two shotguns)."""
    cost: int
    effects: dict[str, float | bool]

    def fits(self, config: WeaponConfig) -> bool:
        if self.weapons:
            return config.weapon_id in self.weapons
        if not self.categories:
            return True
        return config.category in self.categories


ATTACHMENT_TOP_LEVEL_FIELDS = {"attachments"}
ATTACHMENT_FIELDS = {"display_name", "categories", "weapons", "cost", "effects"}
ATTACHMENT_EFFECTS: dict[str, tuple[bool, type, tuple[float, float] | None]] = {
    # key: (allowed, type, (min_exclusive, max_exclusive_or_None))
    "silenced": (True, bool, None),
    "mag_multiplier": (True, float, (1.0, 10.0)),
    "range_bonus": (True, float, (0.0, 100.0)),
    "spread_multiplier": (True, float, (0.0, 1.0)),
    "reload_multiplier": (True, float, (0.0, 1.0)),
}


def validate_attachments_data(
    data: object, weapons: dict[str, WeaponConfig], where: str = "attachments.json"
) -> list[str]:
    if not isinstance(data, dict):
        return [f"{where}: expected an object"]
    errors: list[str] = []
    unknown = set(data) - ATTACHMENT_TOP_LEVEL_FIELDS
    if unknown:
        errors.append(f"{where}: unknown key(s): {', '.join(sorted(unknown))}")
    attachments = data.get("attachments")
    if not isinstance(attachments, dict) or not attachments:
        errors.append(f"{where}: field 'attachments' must be a non-empty object")
        return errors

    display_names: set[str] = set()
    for att_id, spec in attachments.items():
        label = f"{where}: attachment '{att_id}'"
        if not isinstance(spec, dict):
            errors.append(f"{label} must be an object")
            continue
        unknown_keys = set(spec) - ATTACHMENT_FIELDS
        if unknown_keys:
            errors.append(f"{label}: unknown key(s): {', '.join(sorted(unknown_keys))}")
        display_name = spec.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            errors.append(f"{label} needs a non-empty 'display_name'")
        elif display_name in display_names:
            errors.append(f"{label}: duplicate display name '{display_name}'")
        else:
            display_names.add(display_name)

        categories = spec.get("categories")
        if categories is not None:
            if not isinstance(categories, list):
                errors.append(f"{label}: 'categories' must be a list")
            else:
                for category in categories:
                    if category not in WEAPON_CATEGORIES:
                        errors.append(f"{label}: unknown category '{category}'")

        allowlist = spec.get("weapons")
        if allowlist is not None:
            if not isinstance(allowlist, list):
                errors.append(f"{label}: 'weapons' must be a list")
            else:
                for weapon_id in allowlist:
                    if weapon_id not in weapons:
                        errors.append(f"{label}: unknown weapon '{weapon_id}'")

        cost = spec.get("cost")
        if not isinstance(cost, int) or isinstance(cost, bool) or cost < 1:
            errors.append(f"{label}: 'cost' must be a positive int")

        effects = spec.get("effects")
        if not isinstance(effects, dict) or not effects:
            errors.append(f"{label}: 'effects' must be a non-empty object")
            continue
        for key, value in effects.items():
            if key not in ATTACHMENT_EFFECTS:
                errors.append(f"{label}: unknown effect '{key}'")
                continue
            allowed, expected, bounds = ATTACHMENT_EFFECTS[key]
            if not allowed:
                errors.append(f"{label}: effect '{key}' is not implemented")
                continue
            if expected is bool:
                if not isinstance(value, bool):
                    errors.append(f"{label}: effect '{key}' must be bool")
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"{label}: effect '{key}' must be a number")
                continue
            if bounds is not None:
                low, high = bounds
                if not low < value <= high:
                    errors.append(f"{label}: effect '{key}' must be in ({low}, {high}]")
    return errors


SKILL_TOP_LEVEL_FIELDS = {"points_per_xp", "skills"}
SKILL_FIELDS = {
    "display_name",
    "max_level",
    "unlock_rank",
    "cost",
    "effect",
    "magnitude",
    "active",
    "cooldown_ms",
    "duration_ms",
}
POSITIVE_INT_FIELDS = ("max_level",)


def validate_skills_data(
    data: object, ladder: RankLadder | None, where: str = "skills.json"
) -> list[str]:
    from iron_front.server.skills import ACTIVE_EFFECTS

    if not isinstance(data, dict):
        return [f"{where}: expected an object"]
    errors: list[str] = []
    unknown = set(data) - SKILL_TOP_LEVEL_FIELDS
    if unknown:
        errors.append(f"{where}: unknown key(s): {', '.join(sorted(unknown))}")

    points_per_xp = data.get("points_per_xp")
    if (
        not isinstance(points_per_xp, int)
        or isinstance(points_per_xp, bool)
        or points_per_xp < 1
    ):
        errors.append(f"{where}: field 'points_per_xp' must be a positive int")

    skills = data.get("skills")
    if not isinstance(skills, dict) or not skills:
        errors.append(f"{where}: field 'skills' must be a non-empty object")
        return errors

    display_names: set[str] = set()
    for skill_id, spec in skills.items():
        label = f"{where}: skill '{skill_id}'"
        if not isinstance(spec, dict):
            errors.append(f"{label} must be an object")
            continue
        unknown_keys = set(spec) - SKILL_FIELDS
        if unknown_keys:
            errors.append(f"{label}: unknown key(s): {', '.join(sorted(unknown_keys))}")

        display_name = spec.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            errors.append(f"{label} needs a non-empty 'display_name'")
        elif display_name in display_names:
            errors.append(f"{label}: duplicate display name '{display_name}'")
        else:
            display_names.add(display_name)

        max_level = spec.get("max_level")
        if not isinstance(max_level, int) or isinstance(max_level, bool) or max_level < 1:
            errors.append(f"{label}: 'max_level' must be a positive int")

        unlock_rank = spec.get("unlock_rank")
        if not isinstance(unlock_rank, str) or not unlock_rank:
            errors.append(f"{label}: 'unlock_rank' must be a rank name")
        elif ladder is not None and ladder.index_of_rank(unlock_rank) is None:
            errors.append(
                f"{label}: unlock_rank '{unlock_rank}' is not on the rank ladder"
            )

        costs = spec.get("cost")
        if not isinstance(costs, list) or not costs:
            errors.append(f"{label}: 'cost' must be a non-empty list")
        elif isinstance(max_level, int) and len(costs) != max_level:
            errors.append(
                f"{label}: 'cost' needs one entry per level ({max_level}, "
                f"got {len(costs)})"
            )
        else:
            for cost in costs:
                if not isinstance(cost, int) or isinstance(cost, bool) or cost < 1:
                    errors.append(f"{label}: every cost must be a positive int")
                    break

        effect = spec.get("effect")
        if effect not in EFFECTS:
            errors.append(
                f"{label}: unknown effect '{effect}' (known: {', '.join(sorted(EFFECTS))})"
            )
        magnitude = spec.get("magnitude")
        active = spec.get("active", False)
        if effect in ("spread", "reload"):
            if not _type_ok(magnitude, (int, float)) or not 0 < magnitude < 1:
                errors.append(f"{label}: '{effect}' magnitude must be between 0 and 1")
        elif effect == "sprint":
            if not _type_ok(magnitude, (int, float)) or not 0 < magnitude <= 1:
                errors.append(f"{label}: 'sprint' magnitude must be in (0, 1]")
        elif effect == "throw_count" and (
            not isinstance(magnitude, int) or isinstance(magnitude, bool) or magnitude < 1
        ):
            errors.append(f"{label}: 'throw_count' magnitude must be a positive int")
        if active:
            if not isinstance(active, bool):
                errors.append(f"{label}: 'active' must be bool")
            else:
                if effect not in ACTIVE_EFFECTS:
                    errors.append(
                        f"{label}: effect '{effect}' can't be an active skill"
                    )
                cooldown = spec.get("cooldown_ms")
                duration = spec.get("duration_ms")
                if not _type_ok(cooldown, (int, float)) or cooldown <= 0:
                    errors.append(f"{label}: an active skill needs cooldown_ms > 0")
                if not _type_ok(duration, (int, float)) or duration <= 0:
                    errors.append(f"{label}: an active skill needs duration_ms > 0")
    return errors


def _read_json(path: Path) -> tuple[object | None, list[str]]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), []
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"{path.name}: cannot read: {exc}"]


def _load_loadouts(
    path: Path, weapons: dict[str, WeaponConfig], errors: list[str]
) -> dict[str, Loadout]:
    if not path.is_file():
        return {}
    data, read_errors = _read_json(path)
    errors.extend(read_errors)
    if data is None:
        return {}
    validation = validate_loadouts_data(data, weapons)
    if validation:
        errors.extend(validation)
        return {}
    return {
        preset_id: Loadout(
            display_name=spec["display_name"],
            weapons=tuple(spec["weapons"]),
            throws=tuple((k, v) for k, v in (spec.get("throws") or {}).items()),
        )
        for preset_id, spec in data.items()
    }


def _load_loot(
    path: Path, weapons: dict[str, WeaponConfig], errors: list[str]
) -> LootConfig | None:
    if not path.is_file():
        return None
    data, read_errors = _read_json(path)
    errors.extend(read_errors)
    if data is None:
        return None
    validation = validate_loot_data(data, weapons)
    if validation:
        errors.extend(validation)
        return None
    items = tuple((e["item"], e["min"], e["max"]) for e in data["items"])
    return LootConfig(
        interval_ms=float(data["interval_ms"]), max_live=data["max_live"], items=items
    )


class ContentRegistry:
    """Everything under content/, loaded once and looked up by id.

    Maps are indexed by name but parsed lazily and cached -- listing the
    roster is cheap, parsing it all is not, and a zone worker only ever
    needs the map it owns.
    """

    def __init__(self, content_dir: Path = DEFAULT_CONTENT_DIR) -> None:
        self.content_dir = Path(content_dir)
        self.weapons: dict[str, WeaponConfig] = {}
        self.vehicles: dict[str, VehicleConfig] = {}
        self.map_paths: dict[str, Path] = {}
        self.ranks: RankLadder | None = None
        """The rank ladder (Phase 4.1), or None when content/ranks.json is
        absent -- the progression system is then simply off, the same way
        a missing vehicles/ directory means no vehicles."""
        self.kill_xp: int = 0
        self.loadouts: dict[str, Loadout] = {}
        """Named loadout presets (Phase 4.2), or empty when
        content/loadouts.json is absent -- spawn then falls back to
        IRON_FRONT_DEFAULT_WEAPON and consumable costs stay free."""
        self.loot: LootConfig | None = None
        """Loot-drop schedule (Phase 4.2), or None when content/loot.json
        is absent -- no piles ever spawn."""
        self.skills: SkillsConfig | None = None
        """Skill tree (Phase 4.4), or None when content/skills.json is
        absent -- the tree, its menu and its effects are simply off."""
        self.attachments: dict[str, AttachmentDef] = {}
        """Weapon-attachment catalog (Phase 4.5), or empty when
        content/attachments.json is absent -- no attachment exists to
        buy, and the attachment menu says so."""
        self.roles: RolesConfig = RolesConfig(roles={})
        """Staff role catalog (Phase 5.1). Never None: an absent file is
        the "player only" default (empty role set plus the required
        player role is rejected at load, so a real catalog ships)."""
        self.errors: list[str] = []
        self._map_cache: dict[str, MapData] = {}

    @classmethod
    def load(
        cls, content_dir: Path = DEFAULT_CONTENT_DIR, *, strict: bool = True
    ) -> ContentRegistry:
        registry = cls(content_dir)
        registry.reload(strict=strict)
        return registry

    def reload(self, *, strict: bool = True) -> list[str]:
        """Re-read every content file, returning the problems found.

        Safe to call on a running server (Phase 6.5 hot-reload): in
        strict mode a failure raises before any previously loaded content
        is replaced, so a bad edit can't take the live roster down.
        """
        weapons, weapon_errors = self._load_weapons()
        # Vehicles load after weapons: mounted_weapon_id validation
        # cross-checks against the roster that's already loaded.
        vehicles, vehicle_errors = self._load_vehicles(set(weapons))
        map_paths = self._index_maps()
        ranks, kill_xp, ranks_errors = self._load_ranks()
        # Loadouts/loot load after weapons for the same reason: they
        # reference weapon ids and categories.
        loadouts, loot, loadout_errors = self._load_loadouts_and_loot(weapons)
        # Skills load after ranks: unlock_rank names a rung on the ladder.
        skills, skills_errors = self._load_skills(ranks)
        attachments, attachment_errors = self._load_attachments(set(weapons))
        roles, roles_errors = self._load_roles()
        errors = (
            weapon_errors
            + vehicle_errors
            + ranks_errors
            + loadout_errors
            + skills_errors
            + attachment_errors
            + roles_errors
        )

        if errors and strict:
            raise ContentError(errors)

        self.weapons = weapons
        self.vehicles = vehicles
        self.map_paths = map_paths
        self.ranks = ranks
        self.kill_xp = kill_xp
        self.loadouts = loadouts
        self.loot = loot
        self.skills = skills
        self.attachments = attachments
        self.roles = roles
        self.errors = errors
        self._map_cache.clear()
        return errors

    def _load_loadouts_and_loot(
        self, weapons: dict[str, WeaponConfig]
    ) -> tuple[dict[str, Loadout], LootConfig | None, list[str]]:
        """content/loadouts.json + content/loot.json (Phase 4.2). Two
        single optional files, like ranks.json; either absent just turns
        its system off. Consumable references cross-check the weapon
        roster AND its categories -- a preset "giving" 2 Berkel AR15s or
        a loot table dropping rifles would quietly break the inventory's
        guns-aren't-counted rule."""
        errors: list[str] = []
        loadouts = _load_loadouts(self.content_dir / "loadouts.json", weapons, errors)
        loot = _load_loot(self.content_dir / "loot.json", weapons, errors)
        return loadouts, loot, errors

    def _load_roles(self) -> tuple[RolesConfig, list[str]]:
        """content/staff_roles.json (Phase 5.1). A missing file is the
        safest possible default -- everyone a plain player, nobody staff
        -- so it's optional like the rest of content/; a *present* file
        must still define the 'player' role and only known flags."""
        path = self.content_dir / "staff_roles.json"
        if not path.is_file():
            from iron_front.server.staff import RoleDef

            return RolesConfig(
                roles={
                    "player": RoleDef(
                        id="player", name="Player", level=0, permissions=frozenset()
                    )
                }
            ), []
        data, read_errors = _read_json(path)
        errors = list(read_errors)
        if data is None:
            return RolesConfig(roles={}), errors
        roles, validation = role_from_json(data)
        errors.extend(validation)
        if errors:
            return RolesConfig(roles={}), errors
        return roles, []

    def _load_attachments(
        self, weapons: dict[str, WeaponConfig]
    ) -> tuple[dict[str, AttachmentDef], list[str]]:
        """content/attachments.json (Phase 4.5). Weapon allowlists
        cross-check the roster; categories cross-check nothing (a
        category with no weapons is just an attachment nobody can use
        yet -- content growth, not a config error)."""
        path = self.content_dir / "attachments.json"
        if not path.is_file():
            return {}, []
        data, read_errors = _read_json(path)
        errors = list(read_errors)
        if data is None:
            return {}, errors
        errors.extend(validate_attachments_data(data, weapons))
        if errors:
            return {}, errors
        return {
            att_id: AttachmentDef(
                id=att_id,
                display_name=spec["display_name"],
                categories=tuple(spec["categories"]),
                weapons=tuple(spec.get("weapons", ())),
                cost=spec["cost"],
                effects=dict(spec["effects"]),
            )
            for att_id, spec in data["attachments"].items()
        }, []

    def _load_skills(self, ladder: RankLadder | None) -> tuple[SkillsConfig | None, list[str]]:
        """content/skills.json (Phase 4.4). Cross-checks unlock_rank
        names against the ladder loaded a moment earlier -- a skill gated
        on a rank that doesn't exist would be unreachable forever."""
        path = self.content_dir / "skills.json"
        if not path.is_file():
            return None, []
        data, read_errors = _read_json(path)
        errors = list(read_errors)
        if data is None:
            return None, errors
        errors.extend(validate_skills_data(data, ladder))
        if errors:
            return None, errors
        skills = {
            skill_id: SkillDef(
                id=skill_id,
                display_name=spec["display_name"],
                max_level=spec["max_level"],
                unlock_rank=spec["unlock_rank"],
                costs=tuple(spec["cost"]),
                effect=spec["effect"],
                magnitude=float(spec["magnitude"]),
                active=bool(spec.get("active", False)),
                cooldown_ms=float(spec.get("cooldown_ms", 0)),
                duration_ms=float(spec.get("duration_ms", 0)),
            )
            for skill_id, spec in data["skills"].items()
        }
        return SkillsConfig(
            points_per_xp=data["points_per_xp"], skills=skills
        ), []

    def _load_ranks(self) -> tuple[RankLadder | None, int, list[str]]:
        """content/ranks.json (Phase 4.1). A single optional file, unlike
        the per-id roster directories -- there's exactly one ladder."""
        path = self.content_dir / "ranks.json"
        if not path.is_file():
            return None, 0, []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            return None, 0, [f"ranks.json: cannot read: {exc}"]

        errors = validate_ranks_data(data)
        if errors:
            return None, 0, errors

        ladder = RankLadder([Rank(entry["name"], entry["xp"]) for entry in data["ranks"]])
        return ladder, data.get("kill_xp", 0), []

    def _load_weapons(self) -> tuple[dict[str, WeaponConfig], list[str]]:
        weapons: dict[str, WeaponConfig] = {}
        errors: list[str] = []
        weapons_dir = self.content_dir / "weapons"
        if not weapons_dir.is_dir():
            return weapons, [f"content: no weapons directory at {weapons_dir}"]

        for path in sorted(weapons_dir.glob("*.json")):
            weapon_id = path.stem
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"weapon '{weapon_id}': cannot read {path.name}: {exc}")
                continue

            file_errors = validate_weapon_data(data, weapon_id)
            if file_errors:
                errors.extend(file_errors)
                continue
            weapons[weapon_id] = weapon_config_from_dict(data, weapon_id)

        if not weapons and not errors:
            errors.append(f"content: no weapon configs found in {weapons_dir}")
        return weapons, errors

    def _load_vehicles(self, known_weapons: set[str]) -> tuple[dict[str, VehicleConfig], list[str]]:
        vehicles: dict[str, VehicleConfig] = {}
        errors: list[str] = []
        vehicles_dir = self.content_dir / "vehicles"
        if not vehicles_dir.is_dir():
            # Unlike weapons, an empty/missing roster isn't fatal -- a
            # map with no vehicle: directives never needs this directory.
            return vehicles, errors

        for path in sorted(vehicles_dir.glob("*.json")):
            vehicle_id = path.stem
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"vehicle '{vehicle_id}': cannot read {path.name}: {exc}")
                continue

            file_errors = validate_vehicle_data(data, vehicle_id, known_weapons)
            if file_errors:
                errors.extend(file_errors)
                continue
            vehicles[vehicle_id] = vehicle_config_from_dict(data, vehicle_id)

        return vehicles, errors

    def _index_maps(self) -> dict[str, Path]:
        maps_dir = self.content_dir / "maps"
        if not maps_dir.is_dir():
            return {}
        return {path.stem: path for path in sorted(maps_dir.glob("*.map"))}

    def weapon(self, weapon_id: str) -> WeaponConfig:
        try:
            return self.weapons[weapon_id]
        except KeyError:
            known = ", ".join(sorted(self.weapons)) or "none loaded"
            raise ContentError([f"unknown weapon '{weapon_id}' (known: {known})"]) from None

    def default_loadout(self) -> Loadout | None:
        """The spawn outfit: the preset literally named "default", or None
        when content/loadouts.json is absent (IRON_FRONT_DEFAULT_WEAPON
        is then the spawn weapon, the pre-4.2 behavior)."""
        return self.loadouts.get("default")

    def vehicle(self, vehicle_id: str) -> VehicleConfig:
        try:
            return self.vehicles[vehicle_id]
        except KeyError:
            known = ", ".join(sorted(self.vehicles)) or "none loaded"
            raise ContentError([f"unknown vehicle '{vehicle_id}' (known: {known})"]) from None

    def map(self, map_name: str) -> MapData:
        cached = self._map_cache.get(map_name)
        if cached is not None:
            return cached
        path = self.map_paths.get(map_name)
        if path is None:
            known = ", ".join(sorted(self.map_paths)) or "none found"
            raise ContentError([f"unknown map '{map_name}' (known: {known})"])
        map_data = parse_map_file(str(path))
        self._map_cache[map_name] = map_data
        return map_data
