"""Region partitioning for the zone workers (Phase 3.2).

README's server topology: the map is partitioned into regions, each
owned by one worker process. This module is the pure boundary math --
no sockets, no asyncio -- so the partition is fully testable and the
same grid drives owner lookup (gateway routing), handoff detection
(worker-side "you crossed the line"), and ghost-sync scope (who gets
my boundary-band entities).

Grid over the map rectangle, column-major ids (`region = col + row *
cols`). Strips are simple and load-test friendly: with one row, a
player walking the map crosses at most one seam per strip width; the
grid shape is data (`IRON_FRONT_REGION_COLS`/`_ROWS`), not code.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RegionBounds:
    region_id: int
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def contains(self, x: float, y: float) -> bool:
        return self.min_x <= x < self.max_x and self.min_y <= y < self.max_y


class RegionGrid:
    def __init__(
        self,
        width: float,
        height: float,
        cols: int = 1,
        rows: int = 1,
    ) -> None:
        if cols < 1 or rows < 1:
            raise ValueError("region grid needs at least one column and row")
        if width <= 0 or height <= 0:
            raise ValueError("region grid needs a positive map size")
        self.width = float(width)
        self.height = float(height)
        self.cols = cols
        self.rows = rows

    @property
    def count(self) -> int:
        return self.cols * self.rows

    def all_ids(self) -> list[int]:
        return list(range(self.count))

    def bounds(self, region_id: int) -> RegionBounds:
        if not 0 <= region_id < self.count:
            raise ValueError(f"unknown region {region_id} (grid has {self.count})")
        col = region_id % self.cols
        row = region_id // self.cols
        return RegionBounds(
            region_id=region_id,
            min_x=col * self.width / self.cols,
            min_y=row * self.height / self.rows,
            max_x=(col + 1) * self.width / self.cols,
            max_y=(row + 1) * self.height / self.rows,
        )

    def region_for(self, x: float, y: float) -> int:
        """The region owning a point. Points on the max edge belong to
        the last region (clamp) -- a map corner is still owned by
        someone, and `contains` stays half-open for interior points."""
        col = min(int(x / (self.width / self.cols)), self.cols - 1)
        row = min(int(y / (self.height / self.rows)), self.rows - 1)
        return max(col, 0) + max(row, 0) * self.cols

    def neighbors(self, region_id: int) -> list[int]:
        """Orthogonally adjacent regions (a seam crossing moves through
        one of these; diagonal crossings pass through an intermediate
        corner region anyway on a grid this coarse)."""
        col = region_id % self.cols
        row = region_id // self.cols
        out: list[int] = []
        for d_col, d_row in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            n_col, n_row = col + d_col, row + d_row
            if 0 <= n_col < self.cols and 0 <= n_row < self.rows:
                out.append(n_col + n_row * self.cols)
        return out

    def boundary_band(self, region_id: int, band: float) -> RegionBounds:
        """The region's bounds grown inward-facing outward by `band`
        units: entities in this strip are the ones a neighbor can hear,
        so exactly they get ghost-synced (Phase 3.4) instead of the
        whole region."""
        inner = self.bounds(region_id)
        return RegionBounds(
            region_id=region_id,
            min_x=max(inner.min_x - band, 0.0),
            min_y=max(inner.min_y - band, 0.0),
            max_x=min(inner.max_x + band, self.width),
            max_y=min(inner.max_y + band, self.height),
        )
