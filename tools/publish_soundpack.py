"""Repack the sound library and ship it through the update channel
(Phase 6.4).

    IRON_FRONT_PACK_KEY=<pack key> IRON_FRONT_UPDATE_SEED=<seed hex> \
        uv run python tools/publish_soundpack.py \
            --version 1.1.0 --url https://updates.example.com/sounds-1.1.0.dat \
            --changelog "New marketplace ambience"

Runs tools/pack_sounds.py -- which runs the content validator first,
so a broken mapping never gets sealed into what everyone then
downloads -- then writes soundmanifest.json + .sig into --out for
upload next to the app release manifest. Same pinned Ed25519 key, same
manifest format; the client validates the downloaded archive before
swapping it in, so a bad ship is refused on the player's machine too.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iron_front.client.update import (
    ReleaseManifest,
    manifest_to_json,
    sign_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_ENV = "IRON_FRONT_UPDATE_SEED"
PACK_KEY_ENV = "IRON_FRONT_PACK_KEY"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sounds-dir", type=Path, default=REPO_ROOT / "sounds")
    parser.add_argument("--version", required=True)
    parser.add_argument("--url", required=True, help="final https URL of the packed archive")
    parser.add_argument("--changelog", default="")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "dist")
    args = parser.parse_args()

    seed_hex = os.environ.get(SEED_ENV, "").strip()
    if len(seed_hex) != 64:
        parser.error(f"{SEED_ENV} must be 64 hex characters (32 bytes)")
        return 2
    pack_key = os.environ.get(PACK_KEY_ENV, "")
    if not pack_key:
        parser.error(f"{PACK_KEY_ENV} must be set (tools/pack_sounds.py refuses empty keys)")
        return 2

    args.out.mkdir(parents=True, exist_ok=True)
    pack_path = args.out / f"sounds-{args.version}.dat"

    print(f"packing {args.sounds_dir} -> {pack_path} (validator runs first)")
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "pack_sounds.py"),
            "--sounds-dir",
            str(args.sounds_dir),
            "--out",
            str(pack_path),
        ],
        env={**os.environ, PACK_KEY_ENV: pack_key},
        check=False,
    )
    if result.returncode != 0:
        print("pack_sounds failed; not signing anything.", file=sys.stderr)
        return result.returncode

    data = pack_path.read_bytes()
    manifest = ReleaseManifest(
        version=args.version,
        url=args.url,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        changelog=args.changelog,
    )
    manifest_bytes = manifest_to_json(manifest)
    (args.out / "soundmanifest.json").write_bytes(manifest_bytes)
    (args.out / "soundmanifest.json.sig").write_text(
        sign_manifest(manifest_bytes, seed_hex) + "\n", encoding="ascii"
    )
    print(f"archive:     {pack_path} ({manifest.size} bytes)")
    print(f"manifest:    {args.out / 'soundmanifest.json'}")
    print(f"signature:   {args.out / 'soundmanifest.json.sig'}")
    print("upload the archive, manifest, and signature to the update host root.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
