"""Pack the raw sound library into the sealed archive (Phase 2.7, §7a).

    uv run python tools/pack_sounds.py                       # sounds/ -> sounds.dat
    uv run python tools/pack_sounds.py --key "passphrase"    # or IRON_FRONT_PACK_KEY

The key never lives in the source tree (the reference packer hardcoded
its key in this very script; IMPLEMENTATION_PLAN.md §7 records how that
ended). Pass --key or set IRON_FRONT_PACK_KEY. The same key must be set
on the client (IRON_FRONT_PACK_KEY, alongside IRON_FRONT_SOUNDS_DAT) at
play time -- see common/soundpack.py for the container format and the
XOR-vs-AES decision record.

This runs the content validator first (§2.6/§8b): a broken mapping
shouldn't get sealed into the artifact everyone then ships.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOUNDS_DIR = REPO_ROOT / "sounds"
DEFAULT_OUT = REPO_ROOT / "sounds.dat"
DEFAULT_KEY_ENV = "IRON_FRONT_PACK_KEY"

MIN_KEY_LENGTH = 16
"""Not a security theorem -- a floor under "someone typed abc" mistakes.
The threat model is casual extraction (see common/soundpack.py), which a
short key still defeats; a shared understanding that the key is a real
secret is what this enforces."""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sounds-dir", type=Path, default=DEFAULT_SOUNDS_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--key", default=None, help="defaults to $IRON_FRONT_PACK_KEY")
    parser.add_argument(
        "--skip-validate",
        action="store_true",
        help="skip the content validator (CI and the repack pipeline leave this off)",
    )
    args = parser.parse_args()

    key = args.key or os.environ.get(DEFAULT_KEY_ENV)
    if not key:
        print(f"FAIL no key: pass --key or set {DEFAULT_KEY_ENV} (never commit one)")
        return 1
    if len(key) < MIN_KEY_LENGTH:
        print(f"FAIL key too short: at least {MIN_KEY_LENGTH} characters")
        return 1

    if not args.sounds_dir.is_dir():
        print(f"FAIL no sounds directory at {args.sounds_dir}")
        return 1

    if not args.skip_validate:
        # In-process rather than a subprocess: the package may only be
        # importable via PYTHONPATH here, and main()'s argparse would
        # trip over this script's own arguments.
        sys.path.insert(0, str(REPO_ROOT / "tools"))
        os.environ.setdefault(DEFAULT_KEY_ENV, key)
        from validate_content import validate

        from iron_front.server.content.loader import DEFAULT_CONTENT_DIR

        content_dir = Path(os.environ.get("IRON_FRONT_CONTENT_DIR", DEFAULT_CONTENT_DIR))
        problems = validate(content_dir, args.sounds_dir)
        if problems:
            for problem in problems:
                print(f"FAIL {problem}", file=sys.stderr)
            print("FAIL content validation did not pass; not packing.")
            return 1

    from iron_front.common.soundpack import PackWriter

    count = PackWriter(key).pack_directory(args.sounds_dir, args.out)
    size_mb = args.out.stat().st_size / (1024 * 1024)
    print(f"OK  packed {count} file(s) -> {args.out} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
