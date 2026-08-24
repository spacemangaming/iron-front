"""Content-driven sound resolution (README §7/§7a): maps abstract sound
keys (footstep tiletype, weapon fire) to real filenames from the asset
library. Neither the auto-generated footstep registry (scripts/
build_footstep_registry.py, keyed off the library's own `<surface>step<N>`
naming) nor the hand-authored per-weapon mapping follows a single
`<key>.ogg` convention, so this is a lookup layer rather than a naming
scheme the client can just construct a path from.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FOOTSTEPS_PATH = REPO_ROOT / "content" / "sounds" / "footsteps.json"
DEFAULT_WEAPONS_PATH = REPO_ROOT / "content" / "sounds" / "weapons.json"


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
    ) -> None:
        self._footsteps: dict[str, list[str]] = _load_json(footsteps_path)
        self._weapons: dict[str, dict[str, list[str]]] = _load_json(weapons_path)

    def resolve_footstep(self, tiletype: str, rng: random.Random | None = None) -> str | None:
        """A random real filename for this tiletype's footstep family, or
        None if the tiletype has no known mapping (caller decides the
        fallback -- e.g. silence, or a generic default)."""
        candidates = self._footsteps.get(tiletype.lower())
        if not candidates:
            return None
        return (rng or random).choice(candidates)

    def resolve_weapon_sound(
        self, weapon_id: str, key: str, rng: random.Random | None = None
    ) -> str | None:
        """A random real filename for this weapon's `key` sound (e.g.
        "fire", "explode", "deploy"), or None if unmapped."""
        candidates = self._weapons.get(weapon_id, {}).get(key)
        if not candidates:
            return None
        return (rng or random).choice(candidates)

    def resolve_weapon_fire(self, weapon_id: str, rng: random.Random | None = None) -> str | None:
        return self.resolve_weapon_sound(weapon_id, "fire", rng)
