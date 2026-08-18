"""Spatial-awareness hotkeys (Phase 1.11): "where am I" narration and a
radar probe that sonifies the nearest wall/ledge along facing. Both are
client-side and map-only -- the client already holds its own copy of the
loaded map, so neither needs a server round trip.

Radar probe adapted from CoD's radar.py (ray-step + wall/ledge check);
"where am I" is new, built on common/rotation + MapData.zone_at.
"""
from __future__ import annotations

from dataclasses import dataclass

from iron_front.common.mapformat import MapData
from iron_front.common.rotation import dir_to_string, getdir, move

RADAR_MAX_STEPS = 30


@dataclass(frozen=True, slots=True)
class LocationInfo:
    x: float
    y: float
    z: float
    facing_name: str
    zone_name: str | None


def describe_location(
    map_data: MapData, x: float, y: float, z: float, facing: float
) -> LocationInfo:
    zone = map_data.zone_at(x, y, z)
    return LocationInfo(
        x=x,
        y=y,
        z=z,
        facing_name=dir_to_string(getdir(facing)),
        zone_name=zone.name if zone else None,
    )


def location_to_speech(info: LocationInfo) -> str:
    parts = [f"facing {info.facing_name}", f"at {round(info.x)}, {round(info.y)}"]
    if info.zone_name:
        parts.append(f"in {info.zone_name}")
    return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class RadarResult:
    hit: bool
    distance: int
    x: float
    y: float
    tiletype: str | None
    stepped_off_ledge: bool
    """True if the probe passed over undefined ground (CoD's "radarair"
    cue) at any point before resolving -- it keeps going past a ledge
    looking for a wall rather than stopping there."""


def radar_probe(
    map_data: MapData, x: float, y: float, facing: float, max_steps: int = RADAR_MAX_STEPS
) -> RadarResult:
    """Step a probe forward from (x, y) along `facing`, one unit per step,
    until it hits a wall or runs out of steps."""
    px, py = x, y
    stepped_off_ledge = False
    for step in range(1, max_steps + 1):
        moved = move(px, py, 0.0, facing)
        px, py = moved.x, moved.y
        platform = map_data.platform_at(px, py)
        if platform is None:
            stepped_off_ledge = True
            continue
        if platform.is_wall:
            return RadarResult(
                hit=True,
                distance=step,
                x=px,
                y=py,
                tiletype=platform.tiletype,
                stepped_off_ledge=stepped_off_ledge,
            )
    return RadarResult(
        hit=False,
        distance=max_steps,
        x=px,
        y=py,
        tiletype=None,
        stepped_off_ledge=stepped_off_ledge,
    )
