"""Text-based map format (Phase 1.1), adapted from ZHA's `.map` directive
syntax. Shared between client (local rendering/audio) and server
(authoritative collision) -- both need the same parsed structure.

v1 directives: mapname, maxx/maxy/maxz, platform (incl. wall* colliders),
staircase, zone, amb, src, door, sign, spawn, vehicle. Comments start with
`//`. Maps may also declare a short `description` and `style` used by
the accessible post-login map browser.
"""
from __future__ import annotations

from dataclasses import dataclass, field


class MapParseError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class BoundingBox:
    minx: float
    maxx: float
    miny: float
    maxy: float
    minz: float
    maxz: float

    def contains(self, x: float, y: float, z: float) -> bool:
        return (
            self.minx <= x <= self.maxx
            and self.miny <= y <= self.maxy
            and self.minz <= z <= self.maxz
        )

    def contains_xy(self, x: float, y: float) -> bool:
        return self.minx <= x <= self.maxx and self.miny <= y <= self.maxy


@dataclass(frozen=True, slots=True)
class Platform:
    bounds: BoundingBox
    tiletype: str

    @property
    def is_wall(self) -> bool:
        return "wall" in self.tiletype


@dataclass(frozen=True, slots=True)
class Staircase:
    bounds: BoundingBox
    tiletype: str
    axis: str  # "x" or "y"
    reverse: bool


@dataclass(frozen=True, slots=True)
class Door:
    bounds: BoundingBox
    dest_x: float
    dest_y: float
    dest_z: float
    speed: float
    open_sound: str
    close_sound: str


@dataclass(frozen=True, slots=True)
class SoundSource:
    bounds: BoundingBox
    filename: str
    volume: float
    positional: bool  # True for `src` (3D), False for `amb` (2D ambient loop)


@dataclass(frozen=True, slots=True)
class Zone:
    bounds: BoundingBox
    name: str


@dataclass(frozen=True, slots=True)
class Sign:
    x: float
    y: float
    z: float
    message: str


@dataclass(frozen=True, slots=True)
class Spawn:
    x: float
    y: float
    z: float


@dataclass(frozen=True, slots=True)
class VehicleSpawn:
    """Not part of ZHA's original .map syntax (same reasoning as Spawn
    above) -- a vehicle-scale counterpart authored once per map entry;
    the server spawns one Vehicle per entry at startup (Phase 2.4)."""

    x: float
    y: float
    z: float
    vehicle_id: str


@dataclass(slots=True)
class MapData:
    name: str = ""
    description: str = ""
    style: str = ""
    maxx: float = 0.0
    maxy: float = 0.0
    maxz: float = 0.0
    platforms: list[Platform] = field(default_factory=list)
    staircases: list[Staircase] = field(default_factory=list)
    doors: list[Door] = field(default_factory=list)
    sounds: list[SoundSource] = field(default_factory=list)
    zones: list[Zone] = field(default_factory=list)
    signs: list[Sign] = field(default_factory=list)
    spawns: list[Spawn] = field(default_factory=list)
    """Not part of ZHA's original .map syntax (it hardcodes spawns
    elsewhere) -- added here since the world sim needs real coordinates
    and the map file is the natural single source of truth for them."""
    vehicle_spawns: list[VehicleSpawn] = field(default_factory=list)
    """Where the server spawns each map's vehicles at startup (Phase 2.4)."""
    skipped_directives: list[str] = field(default_factory=list)
    """Directives outside v1 scope (e.g. reverb/echo/chest) or otherwise
    unrecognized -- recorded, not fatal, so maps authored with future/extra
    directives still load."""

    def platform_at(self, x: float, y: float) -> Platform | None:
        """Topmost platform under (x, y), by max z; among platforms tied
        for the highest z, the one authored later in the file wins (lets a
        map author layer a floor tile over base terrain at the same
        height, painter's-algorithm style) -- used for footstep tiletype
        and stand height."""
        candidates = [p for p in self.platforms if p.bounds.contains_xy(x, y)]
        if not candidates:
            return None
        max_z = max(p.bounds.maxz for p in candidates)
        for p in reversed(candidates):
            if p.bounds.maxz == max_z:
                return p
        return None

    def is_blocked(self, x: float, y: float, z: float) -> bool:
        """Whether (x, y, z) intersects a wall-tiletype platform."""
        return any(
            p.is_wall and p.bounds.contains(x, y, z) for p in self.platforms
        )

    def zone_at(self, x: float, y: float, z: float) -> Zone | None:
        candidates = [zn for zn in self.zones if zn.bounds.contains(x, y, z)]
        if not candidates:
            return None
        # Smallest-volume zone wins so nested zones (e.g. "a patch of grass"
        # inside "zombie survival") report the more specific name.
        return min(candidates, key=_zone_volume)


def _zone_volume(zone: Zone) -> float:
    b = zone.bounds
    return (b.maxx - b.minx) * (b.maxy - b.miny) * (b.maxz - b.minz)


def _floats(parts: list[str], count: int, directive: str) -> list[float]:
    if len(parts) < count:
        raise MapParseError(f"{directive}: expected at least {count} fields, got {len(parts)}")
    try:
        return [float(p) for p in parts[:count]]
    except ValueError as exc:
        raise MapParseError(f"{directive}: non-numeric field in {parts[:count]}") from exc


def _parse_platform(parts: list[str]) -> Platform:
    if len(parts) == 6:
        minx, maxx, miny, maxy, z = _floats(parts, 5, "platform")
        tiletype = parts[5]
        bounds = BoundingBox(minx, maxx, miny, maxy, z, z)
    elif len(parts) == 7:
        minx, maxx, miny, maxy, minz, maxz = _floats(parts, 6, "platform")
        tiletype = parts[6]
        bounds = BoundingBox(minx, maxx, miny, maxy, minz, maxz)
    else:
        raise MapParseError(f"platform: expected 6 or 7 fields, got {len(parts)}: {parts}")
    return Platform(bounds=bounds, tiletype=tiletype)


def _parse_staircase(parts: list[str]) -> Staircase:
    minx, maxx, miny, maxy, minz, maxz = _floats(parts, 6, "staircase")
    if len(parts) < 9:
        raise MapParseError(f"staircase: expected 9 fields, got {len(parts)}: {parts}")
    tiletype, axis, reverse_str = parts[6], parts[7], parts[8]
    return Staircase(
        bounds=BoundingBox(minx, maxx, miny, maxy, minz, maxz),
        tiletype=tiletype,
        axis=axis,
        reverse=reverse_str in ("1", "true", "True"),
    )


def _parse_door(parts: list[str]) -> Door:
    minx, maxx, miny, maxy, minz, maxz, destx, desty, destz, speed = _floats(
        parts, 10, "door"
    )
    if len(parts) < 12:
        raise MapParseError(f"door: expected 12 fields, got {len(parts)}: {parts}")
    return Door(
        bounds=BoundingBox(minx, maxx, miny, maxy, minz, maxz),
        dest_x=destx,
        dest_y=desty,
        dest_z=destz,
        speed=speed,
        open_sound=parts[10],
        close_sound=parts[11],
    )


def _parse_sound(parts: list[str], positional: bool) -> SoundSource:
    minx, maxx, miny, maxy, minz, maxz, volume = (
        *_floats(parts, 6, "src/amb"),
        float(parts[7]) if len(parts) > 7 else 1.0,
    )
    if len(parts) < 7:
        raise MapParseError(f"src/amb: expected at least 7 fields, got {len(parts)}: {parts}")
    filename = parts[6]
    return SoundSource(
        bounds=BoundingBox(minx, maxx, miny, maxy, minz, maxz),
        filename=filename,
        volume=volume,
        positional=positional,
    )


def _parse_zone(parts: list[str]) -> Zone:
    minx, maxx, miny, maxy, minz, maxz = _floats(parts, 6, "zone")
    name = ":".join(parts[6:]) if len(parts) > 6 else ""
    return Zone(bounds=BoundingBox(minx, maxx, miny, maxy, minz, maxz), name=name)


def _parse_sign(parts: list[str]) -> Sign:
    x, y, z = _floats(parts, 3, "sign")
    message = ":".join(parts[3:]) if len(parts) > 3 else ""
    return Sign(x=x, y=y, z=z, message=message)


def _parse_spawn(parts: list[str]) -> Spawn:
    x, y, z = _floats(parts, 3, "spawn")
    return Spawn(x=x, y=y, z=z)


def _parse_vehicle_spawn(parts: list[str]) -> VehicleSpawn:
    x, y, z = _floats(parts, 3, "vehicle")
    if len(parts) < 4:
        raise MapParseError(f"vehicle: expected 4 fields, got {len(parts)}: {parts}")
    vehicle_id = ":".join(parts[3:])
    return VehicleSpawn(x=x, y=y, z=z, vehicle_id=vehicle_id)


def parse_map(text: str) -> MapData:
    data = MapData()
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("//"):
            continue
        parts = line.split(":")
        directive, args = parts[0], parts[1:]
        try:
            match directive:
                case "mapname":
                    data.name = ":".join(args)
                case "description":
                    data.description = ":".join(args)
                case "style":
                    data.style = ":".join(args)
                case "maxx":
                    data.maxx = float(args[0])
                case "maxy":
                    data.maxy = float(args[0])
                case "maxz":
                    data.maxz = float(args[0])
                case "platform":
                    data.platforms.append(_parse_platform(args))
                case "staircase":
                    data.staircases.append(_parse_staircase(args))
                case "door":
                    data.doors.append(_parse_door(args))
                case "src":
                    data.sounds.append(_parse_sound(args, positional=True))
                case "amb":
                    data.sounds.append(_parse_sound(args, positional=False))
                case "zone":
                    data.zones.append(_parse_zone(args))
                case "sign":
                    data.signs.append(_parse_sign(args))
                case "spawn":
                    data.spawns.append(_parse_spawn(args))
                case "vehicle":
                    data.vehicle_spawns.append(_parse_vehicle_spawn(args))
                case _:
                    data.skipped_directives.append(directive)
        except MapParseError as exc:
            raise MapParseError(f"line {lineno}: {exc}") from exc
        except (IndexError, ValueError) as exc:
            raise MapParseError(f"line {lineno}: malformed {directive!r} directive: {exc}") from exc
    return data


def parse_map_file(path: str) -> MapData:
    with open(path, encoding="utf-8") as f:
        return parse_map(f.read())
