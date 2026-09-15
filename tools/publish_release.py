"""Build and sign a release (Phase 6.2).

    IRON_FRONT_UPDATE_SEED=<seed hex> \
        uv run python tools/publish_release.py --dir dist/client \
            --version 0.2.0 --changelog-file CHANGELOG-0.2.0.txt \
            --url https://updates.example.com/if-0.2.0.zip

Produces, in --out (default dist/):

  if-<version>.zip      the package (whatever --dir contains; partial
                        packages are fine -- the client merges it over
                        the install with .old backups)
  manifest.json         {version, url, sha256, size, changelog}, sorted
                        keys -- these exact bytes are what the client
                        verifies, so they are written once and uploaded
                        unmodified
  manifest.json.sig     Ed25519 signature over those bytes

Upload all four to the update host root the client's
IRON_FRONT_UPDATE_URL points at. The signing seed comes from
IRON_FRONT_UPDATE_SEED; the matching verify key is the one pinned in
common/version.py (the tool prints it so a rotation is one copy-paste).
The seed must never be committed -- the donor hardcoded its packing key
in this very directory tree, and §7 records how that ended.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iron_front.client.update import ReleaseManifest, manifest_to_json, sign_manifest
from iron_front.common.version import RELEASE_PUBKEY

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_ENV = "IRON_FRONT_UPDATE_SEED"


def package_dir(source: Path, out: Path, version: str) -> Path:
    package = out / f"if-{version}.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    return package


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, required=True, help="directory to package")
    parser.add_argument("--version", required=True)
    parser.add_argument("--changelog", default="", help="changelog text (spoken on update)")
    parser.add_argument("--changelog-file", type=Path, default=None)
    parser.add_argument("--url", required=True, help="final https URL of the package zip")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "dist")
    args = parser.parse_args()

    seed_hex = os.environ.get(SEED_ENV, "").strip()
    if len(seed_hex) != 64:
        parser.error(f"{SEED_ENV} must be 64 hex characters (32 bytes)")
        return 2

    changelog = args.changelog
    if args.changelog_file is not None:
        changelog = args.changelog_file.read_text(encoding="utf-8").strip()

    args.out.mkdir(parents=True, exist_ok=True)
    package = package_dir(args.dir, args.out, args.version)
    data = package.read_bytes()
    manifest = ReleaseManifest(
        version=args.version,
        url=args.url,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        changelog=changelog,
    )
    manifest_bytes = manifest_to_json(manifest)
    signature = sign_manifest(manifest_bytes, seed_hex)

    manifest_path = args.out / "manifest.json"
    signature_path = args.out / "manifest.json.sig"
    manifest_path.write_bytes(manifest_bytes)
    signature_path.write_text(signature + "\n", encoding="ascii")

    print(f"package:    {package}")
    print(f"manifest:   {manifest_path}")
    print(f"signature:  {signature_path}")
    print(f"sha256:     {manifest.sha256}")
    print(f"size:       {manifest.size}")
    print(f"verify key: {RELEASE_PUBKEY}")
    print("upload all four files to the update host root.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
