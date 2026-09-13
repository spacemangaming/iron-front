"""Client build & packaging pipeline (Phase 7 / milestone 7).

    uv run python tools/build_client.py --dry-run          # show the plan
    uv run python tools/build_client.py                    # build into dist/client
    IRON_FRONT_UPDATE_SEED=<hex> uv run python tools/build_client.py --sign

Steps, in order, each skippable:

 1. validate content  (tools/validate_content.py -- a silent gun is an
    invisible one for this playerbase, so this gates the build)
 2. pack sounds       (tools/pack_sounds.py -> sounds.dat; needs
    IRON_FRONT_PACK_KEY, the same key clients ship with)
 3. compile           (Nuitka --onefile over src/iron_front/client/main.py;
    run on a real build box -- needs a C compiler and the GUI/audio stack;
    this sandbox reports it missing rather than pretending)
 4. stage             (dist/client/: binary + sounds.dat + content/ + maps --
    exactly what a client needs at runtime, nothing else)
 5. --sign            (tools/publish_release.py: zip + Ed25519-signed
    manifest for the §8b update channel; needs IRON_FRONT_UPDATE_SEED)

The build box wants Python 3.12 (pyproject pins >=3.12,<3.13), Nuitka, and
the project's runtime deps installed. Nothing here needs to run on the same
machine as the game server.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRY = REPO_ROOT / "src" / "iron_front" / "client" / "main.py"
CONTENT_DIR = REPO_ROOT / "content"
MAPS_DIR = CONTENT_DIR / "maps"
DEFAULT_STAGE = REPO_ROOT / "dist" / "client"
PACK_KEY_ENV = "IRON_FRONT_PACK_KEY"
SEED_ENV = "IRON_FRONT_UPDATE_SEED"


def python_cmd() -> str:
    return sys.executable or "python3"


def validate_command() -> list[str]:
    return [python_cmd(), str(REPO_ROOT / "tools" / "validate_content.py")]


def pack_command(out: Path) -> list[str]:
    return [
        python_cmd(),
        str(REPO_ROOT / "tools" / "pack_sounds.py"),
        "--out",
        str(out),
    ]


def nuitka_command(stage: Path, extra: list[str]) -> list[str]:
    cmd = [
        python_cmd(),
        "-m",
        "nuitka",
        "--onefile",
        "--assume-yes-for-downloads",
        "--output-dir",
        str(stage),
        "--output-filename",
        "iron-front-client",  # Nuitka appends .exe/--bin per platform
        "--include-package=iron_front",
        "--include-package=wx",
        "--include-data-dir",
        f"{CONTENT_DIR}=content",
    ]
    sounds = stage / "sounds.dat"
    if sounds.exists():
        cmd += ["--include-data-files", f"{sounds}=sounds.dat"]
    cmd += extra
    cmd += [str(ENTRY)]
    return cmd


def sign_command(stage: Path, version: str, changelog: Path | None) -> list[str]:
    cmd = [
        python_cmd(),
        str(REPO_ROOT / "tools" / "publish_release.py"),
        "--dir",
        str(stage),
        "--version",
        version,
    ]
    if changelog is not None:
        cmd += ["--changelog-file", str(changelog)]
    return cmd


def run_step(name: str, cmd: list[str], dry_run: bool) -> None:
    print(f"[{name}] $ {' '.join(cmd)}")
    if dry_run:
        return
    result = subprocess.run(cmd, cwd=REPO_ROOT, check=False)
    if result.returncode != 0:
        raise SystemExit(f"step '{name}' failed with exit code {result.returncode}")


def stage_artifacts(stage: Path, packed_sounds: Path | None) -> list[Path]:
    """Everything the compiled client reads at runtime, in one place."""
    stage.mkdir(parents=True, exist_ok=True)
    staged: list[Path] = []
    if packed_sounds is not None and packed_sounds.exists():
        target = stage / "sounds.dat"
        shutil.copy2(packed_sounds, target)
        staged.append(target)
    if CONTENT_DIR.exists():
        target = stage / "content"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(CONTENT_DIR, target, ignore=shutil.ignore_patterns("__pycache__"))
        staged.append(target)
    staged.extend(stage.glob("iron-front-client*"))
    return staged


def summarize(stage: Path) -> None:
    print("\n== staged ==")
    for path in sorted(stage.rglob("*")):
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            print(f"  {path.relative_to(stage)}  {path.stat().st_size:>12,} B  sha256:{digest[:16]}…")
    print("next: --sign (needs IRON_FRONT_UPDATE_SEED) to emit the update manifest")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stage", type=Path, default=DEFAULT_STAGE)
    parser.add_argument("--dry-run", action="store_true", help="print the commands, run nothing")
    parser.add_argument("--skip-validate", action="store_true")
    parser.add_argument("--skip-sounds", action="store_true")
    parser.add_argument("--skip-compile", action="store_true")
    parser.add_argument("--nuitka-arg", action="append", default=[], help="extra Nuitka flag")
    parser.add_argument("--sign", action="store_true", help="also emit the signed update manifest")
    parser.add_argument("--version", default=os.environ.get("IRON_FRONT_APP_VERSION", "0.0.0"))
    parser.add_argument("--changelog-file", type=Path, default=None)
    args = parser.parse_args()

    if not ENTRY.exists():
        raise SystemExit(f"client entry point not found: {ENTRY}")

    packed_sounds: Path | None = None
    if not args.skip_validate:
        run_step("validate", validate_command(), args.dry_run)
    if not args.skip_sounds:
        if not args.dry_run and not os.environ.get(PACK_KEY_ENV):
            print(f"warning: {PACK_KEY_ENV} not set -- sounds.dat will be the unsealed layout "
                  "(fine for a dev build; never ship it)")
        packed_sounds = args.stage / "sounds.dat"
        run_step("pack", pack_command(packed_sounds), args.dry_run)
    if not args.skip_compile:
        if not args.dry_run and shutil.which("cc") is None and shutil.which("cl") is None:
            raise SystemExit(
                "no C compiler found -- Nuitka needs one; run this on the build box "
                "(or --dry-run to inspect the commands)"
            )
        run_step("compile", nuitka_command(args.stage, args.nuitka_arg), args.dry_run)
    if not args.dry_run:
        staged = stage_artifacts(args.stage, packed_sounds)
        for path in staged:
            print(f"staged: {path}")
        summarize(args.stage)
    if args.sign:
        if not args.dry_run and not os.environ.get(SEED_ENV):
            raise SystemExit(f"--sign needs {SEED_ENV} (see tools/publish_release.py)")
        run_step("sign", sign_command(args.stage, args.version, args.changelog_file), args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
