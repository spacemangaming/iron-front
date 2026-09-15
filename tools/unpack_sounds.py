"""Unpack the sealed sound archive back into a directory (Phase 2.7).

The dev-side inverse of tools/pack_sounds.py -- for inspecting an
archive or recovering a library whose raw directory is gone. The client
never uses this path: it plays straight out of the archive through the
audio engine's file callbacks.

    uv run python tools/unpack_sounds.py --key "passphrase" [--out unpacked_sounds]
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PACK = REPO_ROOT / "sounds.dat"
DEFAULT_KEY_ENV = "IRON_FRONT_PACK_KEY"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK)
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "unpacked_sounds")
    parser.add_argument("--key", default=None, help="defaults to $IRON_FRONT_PACK_KEY")
    args = parser.parse_args()

    key = args.key or os.environ.get(DEFAULT_KEY_ENV)
    if not key:
        print(f"FAIL no key: pass --key or set {DEFAULT_KEY_ENV}")
        return 1
    if not args.pack.is_file():
        print(f"FAIL no archive at {args.pack}")
        return 1

    from iron_front.common.soundpack import SoundPack, SoundPackError

    try:
        pack = SoundPack(args.pack, key)
    except SoundPackError as exc:
        print(f"FAIL {exc}")
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    for name in pack.names():
        destination = args.out / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(pack.read(name))
    print(f"OK  unpacked {len(pack)} file(s) -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
