"""Smoke clouds and the audio occlusion they cause (plan 2.3b, README §7b).

Smoke is the hardest item on the roster to get right. In a sighted game
it blocks vision; the direct translation here -- blocking hearing -- is
far crueller, because hearing is not one sense among several, it is the
whole interface. A cloud that silenced everything inside it wouldn't be
a tactical tool, it would be a temporary disconnection.

So the model is deliberately partial:

* Occlusion is proportional to how much of the listener->source path
  actually passes through smoke, so a cloud between you and a gunshot
  muffles it while a cloud off to one side does nothing.
* It is capped (MAX_OCCLUSION) well below total. You always keep enough
  signal to locate what is shooting at you; smoke degrades certainty,
  it never removes it.
* It is symmetric. Being inside a cloud muffles what you hear from
  outside by the same amount it muffles you to those outside, so the
  cover it gives you costs you something too.

The geometry lives here, in common/, because the server decides where
clouds are and the client decides what they do to a sound -- both need
the same answer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

MAX_OCCLUSION = 0.75
"""Hard ceiling on how muffled any sound can get from smoke. Total
occlusion would take away the only channel a blind player has; three
quarters is enough to be clearly disorienting while leaving direction
and distance recoverable."""

OCCLUSION_SAMPLES = 12
"""Points sampled along listener->source. Enough to distinguish a path
that clips a cloud's edge from one straight through the middle."""


@dataclass
class SmokeCloud:
    """A sphere of muffling that fades on its own."""

    cloud_id: int
    x: float
    y: float
    z: float
    radius: float
    expires_at: float
    """time.monotonic() timestamp after which the cloud is gone."""

    def contains(self, x: float, y: float, z: float) -> bool:
        return (
            (x - self.x) ** 2 + (y - self.y) ** 2 + (z - self.z) ** 2
        ) <= self.radius**2

    def state(self) -> dict:
        return {
            "id": self.cloud_id,
            "x": self.x,
            "y": self.y,
            "z": self.z,
            "radius": self.radius,
        }


def occlusion_between(
    listener: tuple[float, float, float],
    source: tuple[float, float, float],
    clouds: list[SmokeCloud] | list[dict],
) -> float:
    """How muffled a sound at `source` is for a listener at `listener`,
    from 0.0 (clear) to MAX_OCCLUSION.

    Overlapping clouds do not stack past the cap -- two grenades in the
    same doorway shouldn't be twice as deafening as one.
    """
    if not clouds:
        return 0.0

    spheres = [_as_sphere(c) for c in clouds]
    inside = 0
    for i in range(OCCLUSION_SAMPLES + 1):
        t = i / OCCLUSION_SAMPLES
        point = (
            listener[0] + (source[0] - listener[0]) * t,
            listener[1] + (source[1] - listener[1]) * t,
            listener[2] + (source[2] - listener[2]) * t,
        )
        if any(_within(point, sphere) for sphere in spheres):
            inside += 1

    fraction = inside / (OCCLUSION_SAMPLES + 1)
    return min(fraction, 1.0) * MAX_OCCLUSION


def _as_sphere(cloud: SmokeCloud | dict) -> tuple[float, float, float, float]:
    if isinstance(cloud, dict):
        return (cloud["x"], cloud["y"], cloud.get("z", 0.0), cloud["radius"])
    return (cloud.x, cloud.y, cloud.z, cloud.radius)


def _within(
    point: tuple[float, float, float], sphere: tuple[float, float, float, float]
) -> bool:
    x, y, z, radius = sphere
    return math.dist(point, (x, y, z)) <= radius
