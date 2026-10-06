"""Fail closed when a staged Windows client release is incomplete."""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iron_front.common.soundpack import SoundPack

REQUIRED_MAPS = {
    "old_quarter.map",
    "proving_ground.map",
    "river_crossing.map",
    "storm_archipelago.map",
}
REQUIRED_DLLS = {"fmod.dll", "fmodstudio.dll"}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL {message}")


def _require_pe(path: Path) -> None:
    _require(path.is_file(), f"missing {path.name}")
    _require(path.stat().st_size > 1024, f"{path.name} is unexpectedly small")
    with path.open("rb") as file:
        _require(file.read(2) == b"MZ", f"{path.name} is not a Windows PE file")


def verify(stage: Path) -> None:
    stage = stage.resolve()
    _require(stage.is_dir(), f"stage directory does not exist: {stage}")

    client = stage / "iron-front-client.exe"
    sound_pack = stage / "sounds.dat"
    key_file = stage / "sound-pack.key"
    attribution = stage / "ATTRIBUTION.txt"
    _require_pe(client)
    _require(sound_pack.is_file(), "missing sounds.dat")
    _require(sound_pack.stat().st_size > 100 * 1024 * 1024, "sounds.dat is unexpectedly small")
    _require(key_file.is_file(), "missing sound-pack.key")
    key = key_file.read_text(encoding="utf-8").strip()
    _require(len(key) >= 16, "sound-pack.key is empty or too short")
    _require(attribution.is_file(), "missing FMOD attribution")

    dll_dir = stage / "third_party"
    dll_names = {path.name for path in dll_dir.glob("*.dll")}
    _require(REQUIRED_DLLS <= dll_names, f"missing DLLs: {sorted(REQUIRED_DLLS - dll_names)}")
    for dll_name in REQUIRED_DLLS:
        _require_pe(dll_dir / dll_name)

    maps_dir = stage / "content" / "maps"
    map_names = {path.name for path in maps_dir.glob("*.map")}
    _require(REQUIRED_MAPS <= map_names, f"missing maps: {sorted(REQUIRED_MAPS - map_names)}")

    with SoundPack(sound_pack, key) as archive:
        names = archive.names()
        _require(len(names) >= 100, "sound pack contains too few entries")
        # Exercise decryption and CRC validation at both ends of the payload.
        archive.read(names[0])
        archive.read(names[-1])
        sound_count = len(names)

    digest = hashlib.sha256(client.read_bytes()).hexdigest()
    print(f"OK client release: {client.stat().st_size:,} byte EXE, sha256:{digest}")
    print(
        f"OK payload: {sound_count} sounds, {len(map_names)} maps, "
        f"{len(dll_names)} native DLLs"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, nargs="?", default=Path("dist/client"))
    args = parser.parse_args()
    verify(args.stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
