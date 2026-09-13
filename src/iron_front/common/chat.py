"""Chat scoping (Phase 1.13): global chat is split into language
channels (a message sent in one channel is only heard by players
currently on that same channel), map chat reaches everyone within
LOCAL_CHAT_RANGE_METERS, and private messages reach exactly one named
player. Kept as pure/server-agnostic helpers so recipient resolution is
unit-testable without a running server or a real Entity.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from iron_front.common.rotation import get_2d_distance

LANGUAGE_CHANNELS: dict[str, str] = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "nl": "Dutch",
    "sv": "Swedish",
    "pl": "Polish",
    "cs": "Czech",
    "ro": "Romanian",
    "el": "Greek",
    "uk": "Ukrainian",
    "ru": "Russian",
    "tr": "Turkish",
    "ar": "Arabic",
    "he": "Hebrew",
    "hi": "Hindi",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "vi": "Vietnamese",
    "th": "Thai",
    "id": "Indonesian",
}
"""Code -> display name. Keys double as the wire value (Intent/Announce
data["channel"]); values are what gets spoken."""

DEFAULT_CHANNEL = "en"

LOCAL_CHAT_RANGE_METERS = 100.0


def resolve_channel(value: str | None) -> str | None:
    """Case-insensitive match against a channel code ("es") or its full
    display name ("Spanish"). None/empty/unrecognized all return None --
    caller decides what that means (fall back to a default, or reject)."""
    if not value:
        return None
    key = value.strip().lower()
    if key in LANGUAGE_CHANNELS:
        return key
    for code, name in LANGUAGE_CHANNELS.items():
        if name.lower() == key:
            return code
    return None


CHAT_CHANNELS: tuple[tuple[str, str], ...] = (
    ("global", "Global chat"),
    ("map", "Map chat"),
    ("squad", "Squad chat"),
    ("private", "Private messages"),
    ("kill_feed", "Kill feed"),
)
"""The routable streams (Phase 4.6), each with its spoken label for the
verbosity menu. kill_feed isn't a chat *scope* -- it's the death-event
speech -- but it's exactly the same "how much do you want auto-spoken"
decision, so it lives in the same toggle set."""


@dataclass
class ChatVerbosity:
    """Per-stream hear/hide toggles (README §6: configurable verbosity).

    Pure state + a best-effort JSON persistence pair. Everything the
    player says out loud still *sends*; this only gates what gets
    spoken back -- silencing a channel is a listening choice, not a
    transmission one."""

    audible: dict[str, bool] = field(
        default_factory=lambda: {key: True for key, _label in CHAT_CHANNELS}
    )

    def hears(self, stream: str) -> bool:
        return self.audible.get(stream, True)

    def toggle(self, stream: str) -> bool:
        """Flip one stream; returns the new state."""
        self.audible[stream] = not self.hears(stream)
        return self.audible[stream]

    def save(self, path: Path) -> None:
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.audible), encoding="utf-8")
        except OSError:
            pass  # prefs that can't persist shouldn't crash the game

    @classmethod
    def load(cls, path: Path) -> ChatVerbosity:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                verbosity = cls()
                for key, _label in CHAT_CHANNELS:
                    if isinstance(data.get(key), bool):
                        verbosity.audible[key] = data[key]
                return verbosity
        except (OSError, ValueError):
            pass
        return cls()


def recipients_for_map_chat(
    entities: dict[int, object], sender_id: int, radius: float = LOCAL_CHAT_RANGE_METERS
) -> list[int]:
    """Entity ids (including the sender) within `radius` world units of
    the sender. `entities` values just need .x/.y attributes -- real
    server.entity.Entity instances in production, anything duck-typed the
    same way in tests."""
    sender = entities.get(sender_id)
    if sender is None:
        return []
    return [
        eid
        for eid, entity in entities.items()
        if get_2d_distance(sender.x, sender.y, entity.x, entity.y) <= radius
    ]
