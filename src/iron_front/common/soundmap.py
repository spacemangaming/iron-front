"""Content-driven sound resolution (README §7/§7a): maps abstract sound
keys (footstep tiletype, weapon event) to real filenames from the asset
library. Neither the auto-generated footstep registry (scripts/
build_footstep_registry.py, keyed off the library's own `<surface>step<N>`
naming) nor the hand-authored per-weapon mapping follows a single
`<key>.ogg` convention, so this is a lookup layer rather than a naming
scheme the client can just construct a path from.

Weapons map an event key to a list of interchangeable filenames; the
client picks one at random so a repeated action doesn't machine-gun the
same waveform. Known event keys:

    fire      firing/swinging it
    throw     the throw itself, for weapons with thrown stats
    land      a thrown/fused projectile coming to rest, still live
    explode   detonation, heard from nearby
    explode_far   the same detonation heard from outside the blast --
                  a distant boom, not a muffled near one
    travel    in-flight loop (rocket trail); looped, not a one-shot
    deploy    placing a mine/claymore/shield
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from iron_front.common.paths import DEFAULT_CONTENT_DIR

DEFAULT_FOOTSTEPS_PATH = DEFAULT_CONTENT_DIR / "sounds" / "footsteps.json"
DEFAULT_WEAPONS_PATH = DEFAULT_CONTENT_DIR / "sounds" / "weapons.json"
DEFAULT_VEHICLES_PATH = DEFAULT_CONTENT_DIR / "sounds" / "vehicles.json"

DEFAULT_WEAPON_KEY = "_default"
"""Fallback entry in weapons.json, used when a weapon has no mapping of
its own for an event -- so a newly authored weapon is quiet-but-audible
rather than silent (a silent gun is an accessibility bug, README §7)."""


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class SoundRegistry:
    def __init__(
        self,
        footsteps_path: Path = DEFAULT_FOOTSTEPS_PATH,
        weapons_path: Path = DEFAULT_WEAPONS_PATH,
        vehicles_path: Path = DEFAULT_VEHICLES_PATH,
    ) -> None:
        self._footsteps: dict[str, list[str]] = _load_json(footsteps_path)
        self._weapons: dict[str, dict[str, list[str]]] = _load_json(weapons_path)
        self._vehicles: dict[str, dict[str, list[str]]] = _load_json(vehicles_path)

    def resolve_footstep(self, tiletype: str, rng: random.Random | None = None) -> str | None:
        """A random real filename for this tiletype's footstep family, or
        None if the tiletype has no known mapping (caller decides the
        fallback -- e.g. silence, or a generic default)."""
        candidates = self._footsteps.get(tiletype.lower())
        if not candidates:
            return None
        return (rng or random).choice(candidates)

    def resolve_weapon_sound(
        self, weapon_id: str, event: str, rng: random.Random | None = None
    ) -> str | None:
        """A filename for one weapon event, falling back to the shared
        `_default` entry before giving up."""
        for key in (weapon_id, DEFAULT_WEAPON_KEY):
            candidates = self._weapons.get(key, {}).get(event)
            if candidates:
                return (rng or random).choice(candidates)
        return None

    def resolve_weapon_fire(self, weapon_id: str, rng: random.Random | None = None) -> str | None:
        return self.resolve_weapon_sound(weapon_id, "fire", rng)

    def resolve_vehicle_sound(
        self, vehicle_id: str, event: str, rng: random.Random | None = None
    ) -> str | None:
        """A filename for one vehicle event ("engine", "destroyed") --
        same shape as resolve_weapon_sound, but vehicles have no shared
        `_default` fallback entry (Tier 1's roster is small enough that
        every vehicle just gets its own real mapping)."""
        candidates = self._vehicles.get(vehicle_id, {}).get(event)
        if not candidates:
            return None
        return (rng or random).choice(candidates)

    def weapon_ids(self) -> list[str]:
        """Every weapon with a sound mapping, excluding the fallback entry
        (used by the content validator, plan 2.6)."""
        return sorted(k for k in self._weapons if k != DEFAULT_WEAPON_KEY)

    def sound_files(self) -> set[str]:
        """Every filename referenced by any mapping -- lets the validator
        check them against the asset library in one pass."""
        files: set[str] = set()
        for family in self._footsteps.values():
            files.update(family)
        for events in self._weapons.values():
            for candidates in events.values():
                files.update(candidates)
        for events in self._vehicles.values():
            for candidates in events.values():
                files.update(candidates)
        return files
