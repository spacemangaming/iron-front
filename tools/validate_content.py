"""Content validation (plan 2.6, README §7).

Checks that every sound key referenced by content/ resolves to a real file
in the asset library, and that every weapon has the sounds its behavior
class actually needs. A weapon with no fire sound is not a cosmetic gap
here -- for a player who can only hear the world, a silent gun is an
invisible one, so this runs in CI and before packing (§7a).

    uv run python tools/validate_content.py
    uv run python tools/validate_content.py --sounds-dir /path/to/sounds
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from iron_front.common.mapformat import BoundingBox, MapData, parse_map_file
from iron_front.common.soundmap import DEFAULT_WEAPON_KEY, SoundRegistry
from iron_front.common.soundpack import SoundPack, SoundPackError
from iron_front.server.combat.behavior import WeaponBehavior, behavior_for, is_throwable
from iron_front.server.content.loader import DEFAULT_CONTENT_DIR, ContentRegistry
from iron_front.server.vehicle import WATER_TILETYPES

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOUNDS_DIR = REPO_ROOT / "sounds"

REQUIRED_SOUNDS: dict[WeaponBehavior, tuple[str, ...]] = {
    WeaponBehavior.HITSCAN: ("fire",),
    WeaponBehavior.MELEE: ("fire",),
    WeaponBehavior.PROJECTILE: ("fire",),
    WeaponBehavior.EXPLOSIVE: ("fire", "explode"),
    WeaponBehavior.DEPLOYABLE: ("deploy",),
}
"""What each behavior class must be able to make a noise for. Anything a
player needs to react to has to be audible."""

DEPLOYABLE_KIND_SOUNDS: dict[str, tuple[str, ...]] = {
    "mine": ("explode",),
    "cover": (),
    "resupply": ("use",),
}
"""Extra sounds a deployable needs for its kind. Only mines detonate --
requiring an explosion from a ballistic shield would be nonsense."""


def validate_map_geometry(
    map_name: str, map_data: MapData, registry: ContentRegistry
) -> list[str]:
    """Catch map defects that would strand players or vehicles at runtime."""
    prefix = f"map '{map_name}'"
    problems: list[str] = []
    if not map_data.name.strip():
        problems.append(f"{prefix}: mapname is empty")
    if map_data.maxx <= 0 or map_data.maxy <= 0 or map_data.maxz <= 0:
        problems.append(f"{prefix}: maxx, maxy, and maxz must all be positive")

    def check_bounds(kind: str, index: int, bounds: BoundingBox) -> None:
        if (
            bounds.minx > bounds.maxx
            or bounds.miny > bounds.maxy
            or bounds.minz > bounds.maxz
        ):
            problems.append(f"{prefix}: {kind} {index} has inverted bounds")
            return
        if (
            bounds.minx < 0
            or bounds.maxx > map_data.maxx
            or bounds.miny < 0
            or bounds.maxy > map_data.maxy
            or bounds.minz < 0
            or bounds.maxz > map_data.maxz
        ):
            problems.append(f"{prefix}: {kind} {index} extends outside map bounds")

    bounded = (
        ("platform", map_data.platforms),
        ("staircase", map_data.staircases),
        ("door", map_data.doors),
        ("sound", map_data.sounds),
        ("zone", map_data.zones),
    )
    for kind, entries in bounded:
        for index, entry in enumerate(entries, start=1):
            check_bounds(kind, index, entry.bounds)

    def point_problem(kind: str, index: int, x: float, y: float, z: float) -> bool:
        if not (
            0 <= x <= map_data.maxx
            and 0 <= y <= map_data.maxy
            and 0 <= z <= map_data.maxz
        ):
            problems.append(f"{prefix}: {kind} {index} is outside map bounds")
            return True
        return False

    if len(map_data.spawns) < 2:
        problems.append(f"{prefix}: at least two player spawns are required")
    for index, spawn in enumerate(map_data.spawns, start=1):
        if point_problem("spawn", index, spawn.x, spawn.y, spawn.z):
            continue
        surface = map_data.platform_at(spawn.x, spawn.y)
        if surface is None or surface.is_wall:
            problems.append(f"{prefix}: spawn {index} is not on walkable terrain")
        elif abs(surface.bounds.maxz - spawn.z) > 0.01:
            problems.append(
                f"{prefix}: spawn {index} z={spawn.z:g} does not match "
                f"terrain height {surface.bounds.maxz:g}"
            )

    for index, sign in enumerate(map_data.signs, start=1):
        point_problem("sign", index, sign.x, sign.y, sign.z)

    for index, vehicle_spawn in enumerate(map_data.vehicle_spawns, start=1):
        if point_problem(
            "vehicle spawn", index, vehicle_spawn.x, vehicle_spawn.y, vehicle_spawn.z
        ):
            continue
        surface = map_data.platform_at(vehicle_spawn.x, vehicle_spawn.y)
        if surface is None or surface.is_wall:
            problems.append(f"{prefix}: vehicle spawn {index} is not on terrain")
            continue
        config = registry.vehicles.get(vehicle_spawn.vehicle_id)
        if config is None or config.terrain == "air":
            continue
        on_water = surface.tiletype in WATER_TILETYPES
        if config.terrain == "water" and not on_water:
            problems.append(f"{prefix}: water vehicle spawn {index} is not on water")
        elif config.terrain == "ground" and on_water:
            problems.append(f"{prefix}: ground vehicle spawn {index} is on water")

    return problems


def validate(content_dir: Path, sounds_dir: Path, pack: SoundPack | None = None) -> list[str]:
    problems: list[str] = []

    registry = ContentRegistry(content_dir)
    problems.extend(registry.reload(strict=False))

    sounds = SoundRegistry(
        content_dir / "sounds" / "footsteps.json",
        content_dir / "sounds" / "weapons.json",
        content_dir / "sounds" / "vehicles.json",
    )

    # File existence goes against the archive when one is supplied (the
    # shipped form of the library, Phase 2.7), else the raw directory.
    if pack is not None:
        available = set(pack.names())

        def file_exists(filename: str) -> bool:
            return filename in available

    # 1. Every referenced file exists (in the archive, or on disk).
    elif sounds_dir.is_dir():
        available = {p.name for p in sounds_dir.iterdir() if p.is_file()}

        def file_exists(filename: str) -> bool:
            return filename in available

    else:
        problems.append(f"sounds directory not found: {sounds_dir} (skipping file checks)")

        def file_exists(filename: str) -> bool:
            return True  # unchecked -- the missing-directory problem is already reported

    for filename in sorted(sounds.sound_files()):
        if not file_exists(filename):
            where = "archive" if pack is not None else sounds_dir.name
            problems.append(f"sound file not found in {where}: {filename}")

    # 2. Every weapon can make the noises its behavior class needs.
    for weapon_id, config in sorted(registry.weapons.items()):
        behavior = behavior_for(config)
        keys = list(REQUIRED_SOUNDS.get(behavior, ("fire",)))
        if behavior is WeaponBehavior.DEPLOYABLE:
            keys += list(DEPLOYABLE_KIND_SOUNDS.get(config.deployable_kind or "mine", ()))
        if config.stun_time:
            keys.append("stun")
        if is_throwable(config):
            keys.append("throw")
        for key in keys:
            if sounds.resolve_weapon_sound(weapon_id, key) is None:
                problems.append(
                    f"weapon '{weapon_id}' ({behavior.value}) has no '{key}' sound mapped"
                )

    # 3. Every vehicle can make the noises it needs (Phase 2.4).
    for vehicle_id in sorted(registry.vehicles):
        for key in ("engine", "destroyed"):
            if sounds.resolve_vehicle_sound(vehicle_id, key) is None:
                problems.append(f"vehicle '{vehicle_id}' has no '{key}' sound mapped")

    # 4. Every map's surfaces have footsteps, its sound directives point
    #    at real files, and its vehicle: directives name a real vehicle.
    for map_name, path in sorted(registry.map_paths.items()):
        try:
            map_data = parse_map_file(str(path))
        except Exception as exc:  # noqa: BLE001 -- report, don't abort the run
            problems.append(f"map '{map_name}': cannot parse: {exc}")
            continue

        problems.extend(validate_map_geometry(map_name, map_data, registry))
        for tiletype in sorted({p.tiletype for p in map_data.platforms if not p.is_wall}):
            if sounds.resolve_footstep(tiletype) is None:
                problems.append(
                    f"map '{map_name}': no footstep sound for surface '{tiletype}'"
                )
        for source in map_data.sounds:
            if not file_exists(source.filename):
                problems.append(f"map '{map_name}': sound file not found: {source.filename}")
        for vehicle_spawn in map_data.vehicle_spawns:
            if vehicle_spawn.vehicle_id not in registry.vehicles:
                problems.append(
                    f"map '{map_name}': vehicle spawn references unknown "
                    f"vehicle '{vehicle_spawn.vehicle_id}'"
                )

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Iron Front content")
    parser.add_argument("--content-dir", type=Path, default=DEFAULT_CONTENT_DIR)
    parser.add_argument("--sounds-dir", type=Path, default=DEFAULT_SOUNDS_DIR)
    parser.add_argument(
        "--pack",
        type=Path,
        default=None,
        help="validate against a packed archive (sounds.dat) instead of the raw sounds/ dir",
    )
    parser.add_argument(
        "--key",
        default=None,
        help="archive key, defaults to $IRON_FRONT_PACK_KEY (with --pack)",
    )
    args = parser.parse_args()

    pack: SoundPack | None = None
    if args.pack is not None:
        import os

        key = args.key or os.environ.get("IRON_FRONT_PACK_KEY")
        if not key:
            print("FAIL --pack given but no key (--key or $IRON_FRONT_PACK_KEY)")
            return 1
        try:
            pack = SoundPack(args.pack, key)
        except SoundPackError as exc:
            print(f"FAIL {exc}")
            return 1

    problems = validate(args.content_dir, args.sounds_dir, pack=pack)
    if problems:
        for problem in problems:
            print(f"FAIL {problem}")
        print(f"\n{len(problems)} problem(s) found.")
        return 1

    registry = ContentRegistry.load(args.content_dir, strict=False)
    sounds = SoundRegistry(
        args.content_dir / "sounds" / "footsteps.json",
        args.content_dir / "sounds" / "weapons.json",
        args.content_dir / "sounds" / "vehicles.json",
    )
    print(
        f"OK  {len(registry.weapons)} weapon(s), {len(registry.vehicles)} vehicle(s), "
        f"{len(registry.map_paths)} map(s), {len(sounds.sound_files())} sound file(s) "
        f"referenced (+ '{DEFAULT_WEAPON_KEY}' fallbacks)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
