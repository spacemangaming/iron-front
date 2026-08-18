"""Grid-bucketed interest management (Phase 1.4).

README §4: this is an accessibility requirement, not just an optimization
-- a sighted player can visually filter a crowded screen, a blind player
can't filter a crowded audio feed the same way, so range-based culling of
what each client hears/sees is load-bearing, not optional.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from iron_front.server.entity import Entity

GRID_SIZE = 10.0
"""World units per bucket -- matches ZHA's GRID_SIZE=10 convention."""

INTEREST_RADIUS = 30.0
"""World units. A client only receives state/events for entities within
this range (or itself)."""


def bucket_of(x: float, y: float) -> tuple[int, int]:
    return (int(x // GRID_SIZE), int(y // GRID_SIZE))


def _distance_squared(a: Entity, b: Entity) -> float:
    return (a.x - b.x) ** 2 + (a.y - b.y) ** 2


class InterestGrid:
    """Rebuilt from scratch each tick -- cheap for the entity counts this
    milestone deals with, and avoids incremental-update bugs."""

    def __init__(self, radius: float = INTEREST_RADIUS) -> None:
        self.radius = radius
        self._buckets: dict[tuple[int, int], list[Entity]] = defaultdict(list)

    def rebuild(self, entities: Iterable[Entity]) -> None:
        self._buckets = defaultdict(list)
        for entity in entities:
            self._buckets[bucket_of(entity.x, entity.y)].append(entity)

    def visible_to(self, viewer: Entity) -> list[Entity]:
        """Entities within `radius` of `viewer`, plus the viewer itself."""
        radius_buckets = int(self.radius // GRID_SIZE) + 1
        vx, vy = bucket_of(viewer.x, viewer.y)
        radius_sq = self.radius * self.radius

        visible: list[Entity] = []
        for bx in range(vx - radius_buckets, vx + radius_buckets + 1):
            for by in range(vy - radius_buckets, vy + radius_buckets + 1):
                for entity in self._buckets.get((bx, by), ()):
                    if entity is viewer or _distance_squared(viewer, entity) <= radius_sq:
                        visible.append(entity)
        return visible
