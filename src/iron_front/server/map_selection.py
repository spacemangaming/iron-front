"""Shared server-side protocol for choosing a world after authentication."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

from iron_front.common.crypto import SecureChannel, read_secure_message, send_secure_message
from iron_front.common.protocol import Announce, Intent


def map_display_name(map_id: str, authored_name: str) -> str:
    name = authored_name.strip() or map_id
    return name.replace("_", " ").title()


def map_list_announce(maps: Mapping[str, str]) -> Announce:
    return Announce(
        kind="map_list",
        text="Choose a map to spawn on.",
        data={
            "maps": [
                {"id": map_id, "name": display_name}
                for map_id, display_name in sorted(maps.items())
            ]
        },
    )


async def await_map_selection(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    channel: SecureChannel,
    maps: Mapping[str, str],
) -> str | None:
    """Advertise maps and wait until the client chooses a valid one."""
    await send_secure_message(writer, map_list_announce(maps), channel)
    while True:
        message = await read_secure_message(reader, channel)
        if message is None:
            return None
        if not isinstance(message, Intent) or message.kind != "select_map":
            await send_secure_message(
                writer,
                Announce(kind="map_error", text="Choose a map before spawning."),
                channel,
            )
            continue
        map_id = str(message.data.get("map_id", "")).strip()
        if map_id not in maps:
            await send_secure_message(
                writer,
                Announce(kind="map_error", text="That map is not available."),
                channel,
            )
            continue
        return map_id
