"""Flatten sounds/ into a single directory with sanitized, path-derived names.

Each file's new name is built from its full relative path under sounds/
(directory components + original filename, lowercased, non-alphanumeric
runs collapsed to underscores) so no semantic information from the
original folder structure is lost and no manual guessing about what
each file "is" (fire/reload/etc.) is required.

Example: sounds/ak47/weap_ak47_sl_7y3.wav -> sounds/ak47_weap_ak47_sl_7y3.wav
         sounds/Shared/Chassis/Chatter/foo.wav -> sounds/shared_chassis_chatter_foo.wav

Dry-run by default; pass --apply to actually move files.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

SANITIZE_RE = re.compile(r"[^a-z0-9]+")


def sanitize(token: str) -> str:
    return SANITIZE_RE.sub("_", token.lower()).strip("_")


def build_new_name(root: Path, path: Path) -> str:
    rel_parts = path.relative_to(root).parts
    *dirs, filename = rel_parts
    stem = Path(filename).stem
    ext = Path(filename).suffix.lower()
    parts = [sanitize(d) for d in dirs] + [sanitize(stem)]
    return "_".join(p for p in parts if p) + ext


def plan_moves(root: Path) -> list[tuple[Path, Path]]:
    moves: list[tuple[Path, Path]] = []
    used_names: set[str] = set()

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.parent == root:
            continue  # already flat
        if path.name.endswith(":Zone.Identifier"):
            continue  # shouldn't exist anymore, but skip defensively

        new_name = build_new_name(root, path)
        candidate = new_name
        n = 2
        stem, ext = candidate.rsplit(".", 1) if "." in candidate else (candidate, "")
        while candidate in used_names or (root / candidate).exists():
            candidate = f"{stem}_{n}.{ext}" if ext else f"{stem}_{n}"
            n += 1
        used_names.add(candidate)
        moves.append((path, root / candidate))

    return moves


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sounds_dir", type=Path)
    parser.add_argument("--apply", action="store_true", help="actually move files (default: dry-run)")
    args = parser.parse_args()

    root = args.sounds_dir.resolve()
    moves = plan_moves(root)

    for src, dst in moves:
        print(f"{src.relative_to(root)}  ->  {dst.name}")
    print(f"\n{len(moves)} files planned to move.")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to actually move files.")
        return

    for src, dst in moves:
        src.rename(dst)

    # Remove now-empty subdirectories, deepest first.
    removed = 0
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        try:
            d.rmdir()
            removed += 1
        except OSError:
            pass  # not empty (shouldn't happen) or already removed

    print(f"Moved {len(moves)} files, removed {removed} empty directories.")


if __name__ == "__main__":
    main()
