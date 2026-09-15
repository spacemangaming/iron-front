"""Per-player consumable inventory (Phase 4.2).

Ported in shape from ZHA's utils/inventory.py -- a dict of item -> count
with give/take/cycle semantics -- minus everything that made it a client
module there: globals, pygame input, speech calls and the network sends
all live elsewhere here. Iron Front's inventory is server-authoritative
state; the client only speaks about it.

Only *consumables* are counted (loader.CONSUMABLE_CATEGORIES: throwables
and deployables). Guns stay magazine-ammo -- ZHA counted potions and
grenades, never the rifles, and that split kept its spoken menus
readable, which is exactly the property an audio game needs.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Inventory:
    """One entity's counted items. Counts never go negative: take()
    refuses rather than clamping, so a refused spend is a decision the
    caller reports ("No M67 frags left."), not a silent round-down."""

    counts: dict[str, int] = field(default_factory=dict)

    def count(self, item: str) -> int:
        return self.counts.get(item, 0)

    def give(self, item: str, amount: int) -> int:
        """Add items, returning the new count."""
        if amount <= 0:
            raise ValueError(f"amount must be positive, got {amount}")
        self.counts[item] = self.count(item) + amount
        return self.counts[item]

    def take(self, item: str, amount: int = 1) -> bool:
        """Spend items; False (and no change) when short."""
        if amount <= 0:
            raise ValueError(f"amount must be positive, got {amount}")
        if self.count(item) < amount:
            return False
        remaining = self.count(item) - amount
        if remaining == 0:
            del self.counts[item]
        else:
            self.counts[item] = remaining
        return True

    def reseed(self, starting: dict[str, int]) -> None:
        """Reset to a kit (spawn/respawn/loadout switch). A fresh life
        means a fresh kit, not a top-up of whatever was left."""
        self.counts = dict(starting)

    def snapshot(self) -> dict[str, int]:
        return dict(self.counts)
