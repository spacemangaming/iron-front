"""Wire protocol: length-prefixed JSON messages over TCP.

Placeholder codec for milestone 1 (§5 of the project plan). Swap the JSON
body for msgpack later without changing the framing.
"""
from __future__ import annotations

import asyncio
import json
import struct

HEADER = struct.Struct(">I")  # 4-byte big-endian length prefix


def encode(message: dict) -> bytes:
    body = json.dumps(message).encode("utf-8")
    return HEADER.pack(len(body)) + body


async def read_message(reader: asyncio.StreamReader) -> dict | None:
    """Read one framed message from an asyncio StreamReader, or None on EOF."""
    try:
        header = await reader.readexactly(HEADER.size)
        (length,) = HEADER.unpack(header)
        body = await reader.readexactly(length)
    except asyncio.IncompleteReadError:
        return None
    return json.loads(body.decode("utf-8"))
