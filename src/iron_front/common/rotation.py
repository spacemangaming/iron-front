"""Compass-degree movement/direction math, ported from ZHA's utils/rotation.py.

Convention: 0 = north (+y), 90 = east (+x), 180 = south (-y), 270 = west
(-x), clockwise, matching the reference exactly so ported weapon/movement
behaviour that depends on this math keeps working unchanged.
"""
from __future__ import annotations

import math
from itertools import pairwise

from iron_front.common.vectors import Vector

NORTH = 0
NORTHEAST = 45
EAST = 90
SOUTHEAST = 135
SOUTH = 180
SOUTHWEST = 225
WEST = 270
NORTHWEST = 315

_DIRECTION_NAMES = {
    NORTH: "north",
    NORTHEAST: "northeast",
    EAST: "east",
    SOUTHEAST: "southeast",
    SOUTH: "south",
    SOUTHWEST: "southwest",
    WEST: "west",
    NORTHWEST: "northwest",
}


def calculate_theta(deg: float) -> float:
    return math.radians(deg)


def move(x: float, y: float, z: float, facing_deg: float, turn_deg: float = 0.0) -> Vector:
    """Step one unit from (x, y) in the given compass direction.

    z passes through unchanged -- vertical movement (jump/fall/climb) is
    world-sim territory (Phase 1.3), not compass math.
    """
    deg = (facing_deg + turn_deg) % 360
    theta = calculate_theta(deg)
    return Vector(x=x + math.sin(theta), y=y + math.cos(theta), z=z)


def getdir(facing: float) -> int:
    """Snap a facing angle down to its enclosing 45-degree compass bucket."""
    if facing < NORTH:
        return -1
    buckets = [NORTH, NORTHEAST, EAST, SOUTHEAST, SOUTH, SOUTHWEST, WEST, NORTHWEST]
    for lo, hi in pairwise(buckets):
        if lo <= facing < hi:
            return lo
    return NORTHWEST


def snapleft(direction: float, inc: float = 45) -> float:
    return (direction - inc) % 360


def snapright(direction: float, inc: float = 45) -> float:
    return (direction + inc) % 360


def turnleft(deg: float, inc: float = 45) -> float:
    return (deg - inc) % 360


def turnright(deg: float, inc: float = 45) -> float:
    return (deg + inc) % 360


def snap_compass_left(facing: float, inc: float = 45) -> float:
    """Nearest compass notch counterclockwise of `facing` -- always moves
    at least one notch, even if `facing` already sits exactly on one
    (distinct from turnleft/turnright, which offset by a fixed amount from
    an arbitrary, possibly-unaligned current facing)."""
    candidate = math.floor(facing / inc) * inc
    if abs(candidate - facing) < 1e-9:
        candidate -= inc
    return candidate % 360


def snap_compass_right(facing: float, inc: float = 45) -> float:
    """Nearest compass notch clockwise of `facing` -- always moves at
    least one notch, even if `facing` already sits exactly on one."""
    candidate = math.ceil(facing / inc) * inc
    if abs(candidate - facing) < 1e-9:
        candidate += inc
    return candidate % 360


def dir_to_string(direction: int) -> str:
    return _DIRECTION_NAMES.get(direction, str(direction))


def get_1d_distance(x1: float, x2: float) -> float:
    return abs(x1 - x2)


def get_2d_distance(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2)


def get_3d_distance(x1: float, y1: float, z1: float, x2: float, y2: float, z2: float) -> float:
    return math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2 + (z2 - z1) ** 2)


def calculate_x_y_angle(x1: float, y1: float, x2: float, y2: float, facing_deg: float) -> int:
    """Bearing from (x1, y1) facing `facing_deg` to (x2, y2), in [0, 360)."""
    dx = round(x2) - round(x1)
    dy = round(y2) - round(y1)
    if dx == 0 and dy == 0:
        return 0
    bearing = math.degrees(math.atan2(dx, dy)) % 360
    return round((bearing - facing_deg) % 360)


def clock_position(x1: float, y1: float, x2: float, y2: float, facing_deg: float) -> int:
    """Which clock hour target (x2, y2) sits on from an observer at
    (x1, y1) facing `facing_deg` -- 12 dead ahead, 3 right, 6 behind,
    9 left.

    Clock hours instead of compass degrees for relative callouts because
    they need no mental rotation: "Alice, 2 o'clock, 45 meters" points a
    blind player the right way in one step, the same reason the radar
    probe speaks tiletype+distance rather than coordinates."""
    offset = calculate_x_y_angle(x1, y1, x2, y2, facing_deg)
    hour = round(offset / 30) % 12
    return 12 if hour == 0 else hour


def turn_toward(current: float, target: float, max_delta: float) -> float:
    """Turn `current` toward `target` (both compass degrees) by at most
    `max_delta` degrees this step, via whichever rotation direction is
    shorter -- gradual tracking (a guided projectile correcting toward
    its locked target each tick) rather than an instant snap onto the
    target bearing."""
    diff = (target - current + 180) % 360 - 180  # signed shortest difference, in (-180, 180]
    max_delta = abs(max_delta)
    diff = max(-max_delta, min(max_delta, diff))
    return (current + diff) % 360


def calculate_x_y_string(deg: float) -> str:
    """Narrate a relative bearing for accessible callouts (README §6)."""
    if deg == 0:
        return "straight in front"
    if 0 < deg < 10:
        return "in front and very slightly to the right"
    if 9 < deg < 20:
        return "in front and slightly off to the right"
    if 19 < deg < 40:
        return "in front a little ways off to the right"
    if 39 < deg < 90:
        return "slightly in front and a fair distance off to the right"
    if deg == 90:
        return "straight off to the right"
    if 90 < deg < 120:
        return "slightly behind and far off to the right"
    if 119 < deg < 150:
        return "behind and a little ways off to the right"
    if 149 < deg < 170:
        return "behind and slightly to the right"
    if 169 < deg < 180:
        return "behind and very slightly to the right"
    if deg == 180:
        return "straight behind"
    if 180 < deg < 190:
        return "behind and very slightly to the left"
    if 189 < deg < 200:
        return "behind and slightly to the left"
    if 199 < deg < 220:
        return "behind and a little ways off to the left"
    if 219 < deg < 240:
        return "behind and a fair distance off to the left"
    if 239 < deg < 270:
        return "slightly behind and far off to the left"
    if 270 <= deg < 300:
        return "straight off to the left"
    if 299 < deg < 320:
        return "in front and a ways off to the left"
    if 319 < deg < 340:
        return "in front and a little ways off to the left"
    if 339 < deg < 350:
        return "in front and slightly off to the left"
    if 349 < deg <= 360:
        return "in front and very slightly off to the left"
    return ""
