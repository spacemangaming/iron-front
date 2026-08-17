"""Second pass over an already-flattened sounds/ dir: drop repeated tokens
within each filename (e.g. rocket_57mm_weap_57mm_rocket_fire1.wav ->
rocket_57mm_weap_fire1.wav), keeping first occurrence order.

Only touches token repetition -- doesn't guess semantics. Dry-run by
default; pass --apply to actually rename files.
"""
from __future__ import annotations

import argparse
from pathlib import Path


def dedupe_stem(stem: str) -> str:
    tokens = stem.split("_")
    seen: set[str] = set()
    kept: list[str] = []
    for token in tokens:
        if token in seen:
            continue
        seen.add(token)
        kept.append(token)
    return "_".join(kept)


def plan_renames(root: Path) -> list[tuple[Path, Path]]:
    renames: list[tuple[Path, Path]] = []
    used_names: set[str] = {p.name for p in root.iterdir() if p.is_file()}

    for path in sorted(root.iterdir()):
        if not path.is_file():
            continue
        new_stem = dedupe_stem(path.stem)
        new_name = new_stem + path.suffix.lower()
        if new_name == path.name:
            continue

        candidate = new_name
        n = 2
        while candidate in used_names and candidate != path.name:
            candidate = f"{new_stem}_{n}{path.suffix.lower()}"
            n += 1

        used_names.discard(path.name)
        used_names.add(candidate)
        renames.append((path, root / candidate))

    return renames


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sounds_dir", type=Path)
    parser.add_argument("--apply", action="store_true", help="actually rename files (default: dry-run)")
    args = parser.parse_args()

    root = args.sounds_dir.resolve()
    renames = plan_renames(root)

    for src, dst in renames:
        print(f"{src.name}  ->  {dst.name}")
    print(f"\n{len(renames)} files planned to rename.")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to actually rename files.")
        return

    for src, dst in renames:
        src.rename(dst)
    print(f"Renamed {len(renames)} files.")


if __name__ == "__main__":
    main()
