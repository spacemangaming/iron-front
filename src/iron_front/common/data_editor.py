"""Weapon editor core (Phase 6.5, README §8b).

The donor's editor (ZHA `zh_net_data_editor.py`) was a menu tree over
its network telegram system: pick a category, pick an item, edit
fields, the server writes `weapons/<key>.json` under itself. Iron Front
keeps that shape -- the server owns its content/ directory and writes
to it -- but the field logic lives here, pure and testable, so the wx
frame is only a face:

- `validate_draft` runs the server's own content validator
  (`loader.validate_weapon_data`) -- the same gate a server boot uses,
  so an editor-published weapon can't be one the server would refuse
  next start;
- `sound_candidates` searches a live sound index (the sealed archive's
  entry names, or the raw sounds/ tree) -- the donor's "sound scanner";
- `test_fire_report` derives the combat numbers (damage at range, shots
  to kill, time-to-kill with the mag/reload timeline, rpm) without a
  server round trip -- for an audio-first game the sandbox test-fire is
  hearing the picked sounds and hearing these numbers spoken.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from iron_front.server.content.loader import validate_vehicle_data, validate_weapon_data


@dataclass
class WeaponDraft:
    weapon_id: str
    doc: dict
    reload_on_publish: bool = False
    fire_sound_candidates: list[str] = field(default_factory=list)
    """Filenames the client should rotate through for this weapon's
    gunshot (the sound map is client-side presentation; the stats are
    server-side gameplay). The wx editor writes these to the local
    sound map; the server never sees them."""


def validate_draft(weapon_id: str, doc: dict) -> list[str]:
    """The server's own boot-time validation, one weapon's worth."""
    return validate_weapon_data(doc, weapon_id)


def validate_vehicle_draft(
    vehicle_id: str, doc: dict, known_weapons: set[str] | frozenset[str] = frozenset()
) -> list[str]:
    """Same gate as the weapon editor, vehicle flavor: the roster
    cross-check keeps 6.6's mounted-weapon assignment honest (a typo'd
    id would otherwise silently mean the gun never fires)."""
    return validate_vehicle_data(doc, vehicle_id, known_weapons)


def test_drive_report(doc: dict, mounted_weapon_doc: dict | None = None) -> str:
    """The vehicle flavor of the sandbox test-fire: layout and mobility
    numbers, plus the mounted weapon's own test-fire when one is set."""
    try:
        name = str(doc.get("display_name") or "this vehicle")
        speed = float(doc["speed"])
        hp = float(doc["hp"])
        seats = list(doc["seats"])
    except (KeyError, TypeError, ValueError):
        return "Cannot test drive: the vehicle lacks complete stats."
    terrain = str(doc.get("terrain") or "ground")
    turn_rate = doc.get("turn_rate")
    layout = ", ".join(
        f"{seat}{' (the gun)' if seat == doc.get('weapon_seat') else ''}" for seat in seats
    )
    report = (
        f"Test drive, {name}: {terrain} vehicle, {hp:g} armor, "
        f"{speed:g} units per second, {turn_rate:g} degrees per turn step, "
        f"{len(seats)} seats: {layout}."
    )
    if doc.get("fixed_wing"):
        lo = doc.get("min_altitude")
        hi = doc.get("max_altitude")
        report += f" Fixed wing, altitude band {lo if lo is not None else '?'} to {hi if hi is not None else '?'}"
        climb = doc.get("climb_rate")
        if climb is not None:
            report += f", climbs at {climb:g} units per second"
        report += "."
    if mounted_weapon_doc is not None:
        report += " " + test_fire_report(mounted_weapon_doc)
    return report


def sound_candidates(query: str, index: list[str], limit: int = 20) -> list[str]:
    """Case-insensitive substring search over a live sound index. Empty
    query gives nothing (a full listing of a gigabyte archive is not a
    picker, it's a scrollview)."""
    needle = query.strip().lower()
    if not needle:
        return []
    found = [name for name in index if needle in name.lower()]
    return found[:limit]


def archive_index(pack_names: list[str] | None, sounds_dir: Path | None) -> list[str]:
    """The index a picker searches: the sealed archive's entry names
    when a pack is open, else the raw sounds/ tree. Whichever the
    client is actually playing from (Phase 2.7's rule: addressed and
    serving flip together)."""
    if pack_names:
        return sorted(pack_names)
    if sounds_dir is not None and sounds_dir.is_dir():
        return sorted(
            path.relative_to(sounds_dir).as_posix()
            for path in sounds_dir.rglob("*")
            if path.is_file()
        )
    return []


def test_fire_report(doc: dict, target_hp: float = 100.0, target_range: float = 10.0) -> str:
    """The sandbox test-fire: derived numbers, one sentence per question
    a balancer asks, in speech-friendly phrasing (no tables -- this gets
    read aloud)."""
    try:
        interval_ms = float(doc["fire_interval"])
        max_damage = float(doc["max_damage"])
        min_damage = float(doc["min_damage"])
        weapon_range = float(doc["range"])
    except (KeyError, TypeError, ValueError):
        return "Cannot test fire: the weapon lacks complete stats."
    if interval_ms <= 0 or weapon_range <= 0:
        return "Cannot test fire: fire_interval and range must be positive."

    name = doc.get("display_name") or doc.get("weapon_key") or "this weapon"
    seconds_per_shot = interval_ms / 1000.0
    rpm = 60.0 / seconds_per_shot

    # Hitscan falloff is linear max -> min across the weapon's range.
    falloff = min(max(target_range / weapon_range, 0.0), 1.0)
    damage_at_range = max_damage - (max_damage - min_damage) * falloff
    if damage_at_range <= 0:
        return (
            f"{name} at {target_range:g} meters: damage falls to zero; "
            "this target is out of effective range."
        )
    shots = math.ceil(target_hp / damage_at_range)
    ttk = (shots - 1) * seconds_per_shot

    mag_line = ""
    mag_size = doc.get("mag_size")
    if isinstance(mag_size, int) and not isinstance(mag_size, bool) and mag_size > 0:
        endurance = mag_size * seconds_per_shot
        if shots > mag_size:
            reload_ms = doc.get("reload_time")
            reload_s = float(reload_ms) / 1000.0 if isinstance(reload_ms, (int, float)) else 0.0
            after_reload_shots = shots - mag_size
            ttk = (
                (mag_size - 1) * seconds_per_shot
                + reload_s
                + (after_reload_shots - 1) * seconds_per_shot
            )
            mag_line = (
                f" The magazine empties in {endurance:.1f} seconds, so a kill from full "
                f"takes {mag_size - 1} shots, a reload of {reload_s:.1f} seconds, "
                f"then {after_reload_shots} more."
            )
        else:
            mag_line = f" The magazine endures {endurance:.1f} seconds of fire; no reload needed."

    behavior = doc.get("behavior") or ("projectile" if doc.get("projectile_speed") else "hitscan")
    category = doc.get("category") or "uncategorized"
    auto = "full auto" if doc.get("auto") else "semi auto"

    return (
        f"Test fire, {name}: {category}, {behavior}, {auto}. "
        f"{rpm:.0f} rounds per minute, "
        f"{damage_at_range:.1f} damage at {target_range:g} meters, "
        f"{shots} shots to drop {target_hp:g} health, "
        f"time to kill {ttk:.1f} seconds.{mag_line}"
    )
