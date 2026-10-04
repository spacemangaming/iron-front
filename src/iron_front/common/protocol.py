"""Wire protocol: length-prefixed msgpack messages over TCP (README §5).

Three envelope categories:
  - Intent (client -> server): move, fire, reload, switch weapon, enter/exit
    vehicle, use item, chat -- `kind` distinguishes which, `data` carries
    its fields.
  - StateDelta (server -> client): entity spawn/move/despawn snapshots plus
    discrete events (damage, audio triggers).
  - Announce (server -> client): speech-priority events (kill feed,
    objective changes, low-health) -- kept separate from StateDelta so the
    client can decide what interrupts speech vs. what's just ambient.
"""
from __future__ import annotations

import asyncio
import struct
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

import msgpack

HEADER = struct.Struct(">I")  # 4-byte big-endian length prefix
MAX_FRAME_SIZE = 4 * 1024 * 1024


class FrameTooLargeError(ValueError):
    """A peer advertised a frame too large to safely buffer."""


class Category(StrEnum):
    INTENT = "intent"
    STATE_DELTA = "state_delta"
    ANNOUNCE = "announce"


@dataclass(slots=True)
class Intent:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)
    category: Category = field(default=Category.INTENT, init=False)


@dataclass(slots=True)
class StateDelta:
    entities: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    smoke: list[dict[str, Any]] = field(default_factory=list)
    """Active smoke clouds. State rather than events because a cloud is a
    standing condition -- a client that connects mid-cloud still has to
    know it's there."""
    vehicles: list[dict[str, Any]] = field(default_factory=list)
    """Same reasoning as smoke, for vehicles (Phase 2.4): a vehicle's
    engine loop needs continuous position, and a client joining mid-game
    needs to know it exists at all, not just hear a one-time event."""
    loot: list[dict[str, Any]] = field(default_factory=list)
    """Loot piles within interest range (Phase 4.2). State, not events,
    for the same reason as vehicles: a client that connects after a drop
    still needs to know the pile is there."""
    removed: list[int] = field(default_factory=list)
    """Entity ids the viewer should DROP (Phase 3.5): the per-viewer
    delta is change-tracked, so an entity that left interest range is
    named here instead of being silently absent -- absence used to mean
    "unchanged", and a full-replace client would drop far more than
    walked away."""
    category: Category = field(default=Category.STATE_DELTA, init=False)


@dataclass(slots=True)
class Announce:
    kind: str
    text: str = ""
    priority: str = "normal"
    data: dict[str, Any] = field(default_factory=dict)
    category: Category = field(default=Category.ANNOUNCE, init=False)


Message = Intent | StateDelta | Announce

_CATEGORY_TYPES: dict[str, type[Message]] = {
    Category.INTENT: Intent,
    Category.STATE_DELTA: StateDelta,
    Category.ANNOUNCE: Announce,
}


def encode(message: Message) -> bytes:
    body = msgpack.packb(asdict(message), use_bin_type=True)
    return HEADER.pack(len(body)) + body


def decode(body: bytes) -> Message:
    data = msgpack.unpackb(body, raw=False)
    category = data.pop("category")
    cls = _CATEGORY_TYPES[category]
    return cls(**data)


async def read_message(reader: asyncio.StreamReader) -> Message | None:
    """Read one framed message from an asyncio StreamReader, or None on EOF."""
    try:
        header = await reader.readexactly(HEADER.size)
        (length,) = HEADER.unpack(header)
        if length > MAX_FRAME_SIZE:
            raise FrameTooLargeError(f"frame length {length} exceeds {MAX_FRAME_SIZE}")
        body = await reader.readexactly(length)
    except asyncio.IncompleteReadError:
        return None
    return decode(body)
