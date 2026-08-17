"""3D point/vector, ported from ZHA's utils/vector.py.

Convention (carried over from the reference): +x is east/right, +y is
north/forward, +z is up.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Vector:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)

    def rounded(self) -> tuple[int, int, int]:
        return (round(self.x), round(self.y), round(self.z))

    def distance_to(self, other: Vector) -> float:
        return math.sqrt(
            (other.x - self.x) ** 2 + (other.y - self.y) ** 2 + (other.z - self.z) ** 2
        )
