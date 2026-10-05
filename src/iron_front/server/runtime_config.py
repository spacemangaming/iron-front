"""Environment-backed runtime settings for the game server."""

from __future__ import annotations

import os
from pathlib import Path

from iron_front.common.paths import DEFAULT_CONTENT_DIR

TICK_HZ = 20
DELTA_MAX_ENTITIES = 48
DELTA_HEARTBEAT_S = 1.0

HOST = os.environ.get("IRON_FRONT_HOST", "0.0.0.0")
PORT = int(os.environ.get("IRON_FRONT_PORT", "8765"))
ADMIN_HOST = os.environ.get("IRON_FRONT_ADMIN_HOST", "127.0.0.1")
ADMIN_PORT = int(os.environ.get("IRON_FRONT_ADMIN_PORT", "8766"))
SITE_HOST = os.environ.get("IRON_FRONT_SITE_HOST", "127.0.0.1")
SITE_PORT = int(os.environ.get("IRON_FRONT_SITE_PORT", "8080"))

RESPAWN_DELAY_SECONDS = 3.0
VEHICLE_RESPAWN_SECONDS = float(os.environ.get("IRON_FRONT_VEHICLE_RESPAWN_SECONDS", "90"))
ATTACHMENT_KEY_SEPARATOR = "@"
CHAT_RATE_LIMIT_SECONDS = 1.0
CHAT_MAX_LENGTH = 300
OWNER_USERNAMES: frozenset[str] = frozenset(
    username.strip()
    for username in os.environ.get("IRON_FRONT_OWNER_USERNAMES", "").split(",")
    if username.strip()
)
REPORT_CONTEXT_CHAT_LINES = 5
REPORT_CONTEXT_BUFFER_SIZE = 200
VEHICLE_ENTER_RANGE = 4.0

CONTENT_DIR = Path(os.environ.get("IRON_FRONT_CONTENT_DIR", DEFAULT_CONTENT_DIR))
DEFAULT_WEAPON_ID = os.environ.get("IRON_FRONT_DEFAULT_WEAPON", "grenner_p9")
