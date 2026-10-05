"""Multi-map listener: authenticate once, then route into a selected world."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from pathlib import Path

from iron_front.common.crypto import generate_keypair, perform_server_handshake
from iron_front.common.paths import DEFAULT_CONTENT_DIR
from iron_front.common.protocol import Announce
from iron_front.server.content.loader import ContentRegistry
from iron_front.server.main import Server
from iron_front.server.map_selection import await_map_selection, map_catalog_entry, map_display_name
from iron_front.server.runtime_config import (
    ADMIN_HOST,
    ADMIN_PORT,
    HOST,
    PORT,
    SITE_HOST,
    SITE_PORT,
)

log = logging.getLogger(__name__)


class MapLobby:
    """Own one simulation per shipped map behind a single login endpoint."""

    def __init__(self, content_dir: Path = DEFAULT_CONTENT_DIR) -> None:
        registry = ContentRegistry.load(content_dir)
        if not registry.map_paths:
            raise ValueError(f"no maps found in {content_dir / 'maps'}")
        self.servers = {
            map_id: Server(map_path=path, content_dir=content_dir)
            for map_id, path in sorted(registry.map_paths.items())
        }
        self.map_names = {
            map_id: map_display_name(map_id, server.world.map_data.name)
            for map_id, server in self.servers.items()
        }
        for map_id, server in self.servers.items():
            server.global_chat_bus = partial(self._relay_global_chat, map_id)
        self.auth_server = next(iter(self.servers.values()))
        self._listener: asyncio.Server | None = None

    def map_catalog(self) -> dict[str, dict[str, object]]:
        """Return a fresh catalog so player counts reflect this instant."""
        return {
            map_id: map_catalog_entry(
                map_id,
                server.world.map_data,
                server.content.vehicles,
                player_count=len(server.clients),
            )
            for map_id, server in self.servers.items()
        }

    async def _relay_global_chat(
        self, source_map: str, channel: str, announce: Announce
    ) -> None:
        for map_id, server in self.servers.items():
            if map_id != source_map:
                await server._deliver_global_chat(channel, announce)

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        channel = await perform_server_handshake(
            reader,
            writer,
            generate_keypair(),
            self.auth_server.server_signing_key,
        )
        auth = await self.auth_server._authenticate(reader, writer, channel)
        if auth is None:
            writer.close()
            return
        player_id, username = auth
        while True:
            map_id = await await_map_selection(reader, writer, channel, self.map_catalog())
            if map_id is None:
                writer.close()
                return
            switch_requested = await self.servers[map_id]._serve_authenticated_client(
                reader,
                writer,
                channel,
                player_id,
                username,
                close_writer=False,
            )
            if not switch_requested:
                writer.close()
                return

    async def start(self, host: str = HOST, port: int = PORT) -> asyncio.Server:
        self._listener = await asyncio.start_server(self.handle_client, host, port)
        for server in self.servers.values():
            server.start_ticking()
        bound_port = self._listener.sockets[0].getsockname()[1]
        log.info(
            "map lobby listening on %s:%d with maps: %s",
            host,
            bound_port,
            ", ".join(self.servers),
        )
        return self._listener

    async def stop(self) -> None:
        if self._listener is not None:
            self._listener.close()
            await self._listener.wait_closed()
            self._listener = None
        tasks = []
        for server in self.servers.values():
            for task in (server._tick_task, server._role_seed_task):
                if task is not None:
                    task.cancel()
                    tasks.append(task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self, host: str = HOST, port: int = PORT) -> None:
        from iron_front.server.public_site import start_public_site

        listener = await self.start(host, port)
        admin_runner = await self.auth_server.start_web_admin(ADMIN_HOST, ADMIN_PORT)
        site_runner = await start_public_site(self, SITE_HOST, SITE_PORT)
        try:
            async with listener:
                await listener.serve_forever()
        finally:
            await site_runner.cleanup()
            await admin_runner.cleanup()
            await self.stop()
