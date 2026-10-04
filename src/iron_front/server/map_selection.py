"""Shared server-side protocol for choosing a world after authentication."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from iron_front.common.crypto import SecureChannel, read_secure_message, send_secure_message
from iron_front.common.mapformat import MapData
from iron_front.common.protocol import Announce, Intent


def map_display_name(map_id: str, authored_name: str) -> str:
    name = authored_name.strip() or map_id
    return name.replace("_", " ").title()


def map_catalog_entry(
    map_id: str,
    map_data: MapData,
    vehicles: Mapping[str, Any],
    *,
    player_count: int,
) -> dict[str, object]:
    """Build the map browser's server-authoritative, live metadata row."""
    vehicle_names: set[str] = set()
    domains: set[str] = set()
    domain_names = {"ground": "Ground", "water": "Naval", "air": "Air"}
    for spawn in map_data.vehicle_spawns:
        config = vehicles.get(spawn.vehicle_id)
        if config is None:
            continue
        vehicle_names.add(str(config.display_name))
        domains.add(domain_names.get(str(config.terrain), str(config.terrain).title()))
    return {
        "id": map_id,
        "name": map_display_name(map_id, map_data.name),
        "description": map_data.description,
        "style": map_data.style or "Open combat",
        "width": map_data.maxx,
        "height": map_data.maxy,
        "player_count": player_count,
        "vehicles": sorted(vehicle_names),
        "domains": sorted(domains),
    }


def map_list_announce(maps: Mapping[str, Mapping[str, object]]) -> Announce:
    return Announce(
        kind="map_list",
        text="Choose a map to spawn on.",
        data={"maps": [dict(entry) for _, entry in sorted(maps.items())]},
    )


async def await_map_selection(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    channel: SecureChannel,
    maps: Mapping[str, Mapping[str, object]],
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
