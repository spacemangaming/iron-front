"""Runtime paths that work from both a source checkout and an installed wheel."""
from __future__ import annotations

import os
import sysconfig
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PACKAGE_DIR.parents[1]


def content_dir() -> Path:
    override = os.environ.get("IRON_FRONT_CONTENT_DIR", "").strip()
    if override:
        return Path(override)
    checkout = SOURCE_ROOT / "content"
    if checkout.is_dir():
        return checkout
    return Path(sysconfig.get_path("data")) / "share" / "iron-front" / "content"


DEFAULT_CONTENT_DIR = content_dir()


def website_dir() -> Path:
    override = os.environ.get("IRON_FRONT_WEBSITE_DIR", "").strip()
    if override:
        return Path(override)
    checkout = SOURCE_ROOT / "website"
    if checkout.is_dir():
        return checkout
    return Path(sysconfig.get_path("data")) / "share" / "iron-front" / "website"


DEFAULT_WEBSITE_DIR = website_dir()
