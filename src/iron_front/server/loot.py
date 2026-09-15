"""World loot drops (Phase 4.2).

Shaped after ZHA's server/modules/entities/loot.py: a timer scatters
counted items onto the map and players walk over and grab them. What's
dropped here is deliberately *not* ZHA's whole armory -- the loot table
(loader-validated) only lists consumables, so loot feeds the throwables/
deployables economy rather than becoming a second weapon-unlock system.

Placement strategy is Iron Front's own: piles drop near spawn points,
because a spawn point is by construction somewhere a player can stand --
"loot spawns inside a wall" is a bug class ZHA's random scatter had.
"""
from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass

from iron_front.server.content.loader import LootConfig


@dataclass
class LootPile:
    loot_id: int
    item: str
    amount: int
    x: float
    y: float
    z: float

    def state(self) -> dict:
        return {
            "loot_id": self.loot_id,
            "item": self.item,
            "amount": self.amount,
            "x": self.x,
            "y": self.y,
            "z": self.z,
        }


class LootSim:
    """Spawn/pickup bookkeeping for loot piles.

    `spawn_position` is injected: the sim knows *when* and *what* to
    drop, the server knows *where* (it owns the map). The injected
    callable returns None when no legal spot exists this tick, and the
    drop is skipped -- never deferred into a wall."""

    def __init__(
        self,
        config: LootConfig,
        spawn_position: Callable[[], tuple[float, float, float] | None],
        rng: random.Random | None = None,
    ) -> None:
        self.config = config
        self._spawn_position = spawn_position
        self._rng = rng or random.Random()
        self.piles: dict[int, LootPile] = {}
        self._next_id = 1
        self._next_drop_at: float | None = None

    def step(
        self, now: float | None = None
    ) -> list[LootPile]:
        """Drop the next pile(s) when the interval has elapsed, up to
        max_live. Returns the piles created this tick. The clock starts
        on the first step (a server that just booted doesn't instantly
        rain the full cap)."""
        now = now if now is not None else time.monotonic()
        if self._next_drop_at is None:
            self._next_drop_at = now + self.config.interval_ms / 1000.0
            return []
        if now < self._next_drop_at or len(self.piles) >= self.config.max_live:
            return []

        self._next_drop_at = now + self.config.interval_ms / 1000.0
        item, low, high = self._rng.choice(self.config.items)
        position = self._spawn_position()
        if position is None:
            return []
        x, y, z = position
        pile = LootPile(
            loot_id=self._next_id,
            item=item,
            amount=self._rng.randint(low, high),
            x=x,
            y=y,
            z=z,
        )
        self.piles[pile.loot_id] = pile
        self._next_id += 1
        return [pile]

    def pickup(self, loot_id: int) -> LootPile | None:
        """Remove and return a pile (someone took it), or None if the id
        is stale -- two players mashing interact must not double-grant."""
        return self.piles.pop(loot_id, None)
