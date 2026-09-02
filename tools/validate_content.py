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

from iron_front.common.mapformat import parse_map_file
from iron_front.common.soundmap import DEFAULT_WEAPON_KEY, SoundRegistry
from iron_front.server.combat.behavior import WeaponBehavior, behavior_for, is_throwable
from iron_front.server.content.loader import DEFAULT_CONTENT_DIR, ContentRegistry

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


def validate(content_dir: Path, sounds_dir: Path) -> list[str]:
    problems: list[str] = []

    registry = ContentRegistry(content_dir)
    problems.extend(registry.reload(strict=False))

    sounds = SoundRegistry(
        content_dir / "sounds" / "footsteps.json",
        content_dir / "sounds" / "weapons.json",
        content_dir / "sounds" / "vehicles.json",
    )

    # 1. Every referenced file exists on disk.
    if sounds_dir.is_dir():
        available = {p.name for p in sounds_dir.iterdir() if p.is_file()}
        for filename in sorted(sounds.sound_files()):
            if filename not in available:
                problems.append(f"sound file not found in {sounds_dir.name}/: {filename}")
    else:
        problems.append(f"sounds directory not found: {sounds_dir} (skipping file checks)")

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

        for tiletype in sorted({p.tiletype for p in map_data.platforms if not p.is_wall}):
            if sounds.resolve_footstep(tiletype) is None:
                problems.append(
                    f"map '{map_name}': no footstep sound for surface '{tiletype}'"
                )
        if sounds_dir.is_dir():
            for source in map_data.sounds:
                if not (sounds_dir / source.filename).exists():
                    problems.append(
                        f"map '{map_name}': sound file not found: {source.filename}"
                    )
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
    args = parser.parse_args()

    problems = validate(args.content_dir, args.sounds_dir)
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
