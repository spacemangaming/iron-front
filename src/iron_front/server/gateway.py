"""The gateway (Phase 3.1): the single client-facing process.

Accepts TCP, runs the NaCl handshake and auth exactly as the
single-process server always did (the appeal + ban gate included),
then stops being special: it relays decrypted intents to whichever
zone worker owns the player and encrypts whatever comes back. The
client socket never moves -- a handoff (3.3) is the gateway repointing
its route, invisible to the player.

For the load-test milestone the gateway and one worker can run
in-process (`serve_cluster`); the split is along these seams when a
real multi-process deployment is warranted.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from iron_front.common.crypto import (
    generate_keypair,
    perform_server_handshake,
    read_secure_message,
    send_secure_message,
)
from iron_front.common.ipc import (
    IpcClient,
    IpcHub,
    decode_game_message,
    encode_game_message,
    topic_for_worker,
)
from iron_front.common.protocol import Intent
from iron_front.server.main import Server
from iron_front.server.map_selection import await_map_selection, map_catalog_entry
from iron_front.server.region import RegionGrid
from iron_front.server.runtime_config import (
    ADMIN_HOST,
    ADMIN_PORT,
    SITE_HOST,
    SITE_PORT,
)
from iron_front.server.worker import GATEWAY_NAME, ZoneWorker, worker_name_for_region

log = logging.getLogger(__name__)


class Gateway:
    def __init__(
        self,
        auth_server: Server,
        grid: RegionGrid,
        hub: IpcHub,
        workers: list[ZoneWorker],
    ) -> None:
        self.auth_server = auth_server
        """A full Server used only for its auth path (handshake, login/
        register/appeal, ban gate). In the in-process deployment it can
        also be one of the workers' sims; in a split deployment it's a
        bare Server that accepts nothing."""
        self.grid = grid
        self.hub = hub
        self.workers = {worker.name: worker for worker in workers}
        self.ipc = IpcClient(GATEWAY_NAME)
        self.clients: dict[str, tuple[asyncio.StreamWriter, object]] = {}
        """player_id -> (writer, channel) -- the socket that never moves."""
        self.routes: dict[str, str] = {}
        """player_id -> worker name."""
        self._server: asyncio.Server | None = None
        self._running = False

    async def start(self, host: str, port: int, hub_host: str, hub_port: int) -> None:
        await self.ipc.connect(hub_host, hub_port, {topic_for_worker(GATEWAY_NAME)})
        self._server = await asyncio.start_server(self._on_client, host, port)
        bound = self._server.sockets[0].getsockname()[1]
        log.info("gateway listening on %s:%d (%d workers)", host, bound, len(self.workers))
        self._running = True
        asyncio.create_task(self._from_workers())

    async def stop(self) -> None:
        self._running = False
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        if self.ipc._writer is not None:  # type: ignore[union-attr]
            self.ipc._writer.close()  # type: ignore[union-attr]

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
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
        key = str(player_id)
        worker = self._worker_for(player_id)
        try:
            while True:
                selected = await await_map_selection(
                    reader,
                    writer,
                    channel,
                    self.map_catalog(),
                )
                if selected is None:
                    return
                self.clients[key] = (writer, channel)
                self.routes[key] = worker.name
                log.info("gateway routed %s to %s", username, worker.name)
                await self.ipc.publish(
                    topic_for_worker(worker.name),
                    {"type": "attach", "player_id": key, "username": username},
                )
                while True:
                    message = await read_secure_message(reader, channel)
                    if message is None:
                        return
                    if not isinstance(message, Intent):
                        continue
                    if message.kind == "leave_map":
                        route = self.routes.get(key, worker.name)
                        # Stop worker frames reaching this socket before
                        # the selector starts writing its catalog.
                        self.clients.pop(key, None)
                        self.routes.pop(key, None)
                        await self.ipc.publish(
                            topic_for_worker(route),
                            {"type": "client_lost", "player_id": key},
                        )
                        break
                    await self.ipc.publish(
                        topic_for_worker(self.routes.get(key, worker.name)),
                        {
                            "type": "intent",
                            "player_id": key,
                            "message": encode_game_message(message),
                        },
                    )
        except (ConnectionResetError, asyncio.IncompleteReadError):
            pass
        finally:
            log.info("gateway lost client %s", username)
            if key in self.clients:
                await self.ipc.publish(
                    topic_for_worker(self.routes.get(key, worker.name)),
                    {"type": "client_lost", "player_id": key},
                )
            self.clients.pop(key, None)
            self.routes.pop(key, None)
            writer.close()

    def map_catalog(self) -> dict[str, dict[str, object]]:
        """Expose live cluster status to map selection and the public site."""
        return {
            self.auth_server.map_id: map_catalog_entry(
                self.auth_server.map_id,
                self.auth_server.world.map_data,
                self.auth_server.content.vehicles,
                player_count=len(self.clients),
            )
        }

    def _worker_for(self, player_id: uuid.UUID) -> ZoneWorker:
        """New players go to the worker owning the default spawn area --
        spawn position is the worker's business, so drift from it is
        corrected by an immediate handoff rather than predicted here."""
        return self.workers[worker_name_for_region(0)]

    async def _from_workers(self) -> None:
        while self._running:
            payload = await self.ipc.receive()
            if payload is None:
                await asyncio.sleep(0.05)
                continue
            client = self.clients.get(str(payload.get("player_id", "")))
            if client is None:
                continue  # entity's client vanished mid-flight; drop the frame
            writer, channel = client
            try:
                message = decode_game_message(payload["message"])
            except (ValueError, KeyError, TypeError):
                log.exception("gateway got an undecodable frame from a worker")
                continue
            try:
                await send_secure_message(writer, message, channel)
            except (ConnectionResetError, OSError):
                pass


async def serve_cluster(
    host: str = "127.0.0.1",
    port: int = 8765,
    regions: int = 1,
    *,
    admin_host: str = ADMIN_HOST,
    admin_port: int = ADMIN_PORT,
    site_host: str = SITE_HOST,
    site_port: int = SITE_PORT,
) -> None:
    """The README's topology in one process (dev default): a gateway, an
    IPC hub, and `regions` zone workers, each owning a strip of the
    map. Splitting into real processes later is moving these classes,
    not rewriting them."""
    hub = IpcHub()
    hub_port = await hub.start("127.0.0.1", 0)
    auth_server = Server()
    map_data = auth_server.world.map_data
    grid = RegionGrid(max(map_data.maxx, 1.0), max(map_data.maxy, 1.0), cols=regions)
    workers = [
        ZoneWorker(worker_name_for_region(region_id), region_id, grid, Server())
        for region_id in range(regions)
    ]
    gateway = Gateway(auth_server, grid, hub, workers)
    started_workers: list[ZoneWorker] = []
    admin_runner = None
    site_runner = None
    try:
        await gateway.start(host, port, "127.0.0.1", hub_port)
        for worker in workers:
            await worker.start("127.0.0.1", hub_port)
            started_workers.append(worker)

        # The production manager runs this cluster entry point rather than
        # MapLobby.run(), so the auxiliary HTTP listeners must be owned here.
        from iron_front.server.public_site import start_public_site

        admin_runner = await auth_server.start_web_admin(admin_host, admin_port)
        site_runner = await start_public_site(gateway, site_host, site_port)
        log.info("cluster up: gateway on %s:%d, %d worker(s)", host, port, regions)
        await asyncio.Event().wait()  # run until cancelled
    finally:
        if site_runner is not None:
            await site_runner.cleanup()
        if admin_runner is not None:
            await admin_runner.cleanup()
        for worker in reversed(started_workers):
            await worker.stop()
        await gateway.stop()
        await hub.stop()
