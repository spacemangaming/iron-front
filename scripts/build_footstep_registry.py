"""Content pipeline tool (README §7): scans sounds/ for the library's own
`<surface><variant?>step<N>.<ext>` naming pattern and writes a registry
mapping surface family -> real filenames, so footstep playback isn't
guessing at a `footstep_<tiletype>.wav` convention the actual asset
library never followed.

Run whenever sounds/ changes:
    uv run python scripts/build_footstep_registry.py
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SOUNDS_DIR = REPO_ROOT / "sounds"
OUTPUT_PATH = REPO_ROOT / "content" / "sounds" / "footsteps.json"

# Matches e.g. "concrete14step3" -> family "concrete", or "appartmentstep1"
# -> family "appartment" (no digit before "step" is fine, \d* allows zero).
FOOTSTEP_PATTERN = re.compile(r"^(.+?)\d*step\d+$", re.IGNORECASE)


def build_registry(sounds_dir: Path) -> dict[str, list[str]]:
    families: dict[str, list[str]] = defaultdict(list)
    if not sounds_dir.is_dir():
        return {}
    for path in sorted(sounds_dir.iterdir()):
        if not path.is_file():
            continue
        match = FOOTSTEP_PATTERN.match(path.stem)
        if match is None:
            continue
        family = match.group(1).lower()
        families[family].append(path.name)
    return dict(sorted(families.items()))


def main() -> None:
    registry = build_registry(SOUNDS_DIR)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2, sort_keys=True)
        f.write("\n")
    total_files = sum(len(v) for v in registry.values())
    print(f"{len(registry)} surface families, {total_files} files -> {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
