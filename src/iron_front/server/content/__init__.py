"""Content registry (Phase 2.1): loading and validating the data-driven
game content under content/ -- weapons, maps, and (later) vehicles,
ranks, loadouts, loot."""
from __future__ import annotations

from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_weapon_data,
)

__all__ = ["ContentError", "ContentRegistry", "validate_weapon_data"]
