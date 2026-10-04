"""Filesystem locations and localization preferences for gameplay."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from iron_front.common.i18n import IDENTITY, LanguageTable
from iron_front.common.paths import DEFAULT_CONTENT_DIR

log = logging.getLogger("iron_front.client.game.preferences")


def chat_settings_path() -> Path:
    """Return the persistent per-channel verbosity settings path."""
    return _settings_path("IRON_FRONT_CHAT_SETTINGS", "chat_verbosity.json")


def audio_settings_path() -> Path:
    return _settings_path("IRON_FRONT_AUDIO_SETTINGS", "audio.json")


def keymap_path() -> Path:
    return _settings_path("IRON_FRONT_KEYMAP_SETTINGS", "keymap.json")


def tutorial_path() -> Path:
    return _settings_path("IRON_FRONT_TUTORIAL_SETTINGS", "tutorial.json")


def _settings_path(environment_name: str, filename: str) -> Path:
    override = os.environ.get(environment_name)
    if override:
        return Path(override)
    return Path.home() / ".iron_front" / filename


def load_language_table() -> LanguageTable:
    """Load the selected table, degrading safely to English on errors."""
    language = os.environ.get("IRON_FRONT_LANG", "en").strip()
    if not language or language.lower() == "en":
        return IDENTITY
    table, errors = LanguageTable.load(
        DEFAULT_CONTENT_DIR / "lang" / f"{language}.lng", language
    )
    for error in errors:
        log.warning("%s", error)
    return table
