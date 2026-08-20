"""Chat scoping (Phase 1.13): global chat is split into language
channels (a message sent in one channel is only heard by players
currently on that same channel), map chat reaches everyone within
LOCAL_CHAT_RANGE_METERS, and private messages reach exactly one named
player. Kept as pure/server-agnostic helpers so recipient resolution is
unit-testable without a running server or a real Entity.
"""
from __future__ import annotations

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
