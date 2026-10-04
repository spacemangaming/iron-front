"""A zone worker (Phase 3.2/3.3): one process running one region's
slice of the sim.

Composition, not surgery: a ZoneWorker owns a complete `Server` (the
whole sim -- world, vehicles, chat, staff) and drives it through the
seams that already exist. Attached players get a QueuedConnection, so
the sim doesn't know or care that its output is relayed over the IPC
bus to the gateway instead of written to a socket. Inbound intents
arrive the same way and go straight to `handle_intent`.

Boundary ownership (3.3): every 100ms the worker checks its entities
against the region grid; anyone outside the owned region is serialized
and published to the target worker's direct topic, then despawned
locally. The gateway simultaneously retargets the client's relay, so
the player's socket never notices. Ghost sync (3.4) -- hearing players
just across the seam -- publishes this region's boundary-band entities
to the neighbors' zone topics each tick.

Known limitation, stated plainly: per-worker in-memory state that
isn't entity-shaped (squads' rosters, mute/freeze timers) does not
follow a handoff yet; squads spanning a seam land with the
state-sharing milestone. The load-test exit criterion is about the
movement/audio seam, which this slice does serve.
"""
from __future__ import annotations

import asyncio
import logging
import uuid

from iron_front.common.ipc import (
    TOPIC_CHAT_GLOBAL,
    IpcClient,
    decode_game_message,
    encode_game_message,
    topic_for_worker,
    topic_for_zone,
)
from iron_front.common.protocol import Announce, Intent
from iron_front.server.main import Server
from iron_front.server.region import RegionGrid
from iron_front.server.transport import Connection, QueuedConnection

log = logging.getLogger(__name__)

GATEWAY_NAME = "gateway"
HANDOFF_CHECK_S = 0.1
GHOST_BAND = 10.0
"""Units of strip beyond the region edge whose entities neighbors hear
-- the interest radius is 30, so a 10-unit band covers a standing
listener near the seam; the full band design (syncing only the band
instead of everything) lands with the ghost materialization milestone."""


class ZoneWorker:
    def __init__(
        self,
        name: str,
        region_id: int,
        grid: RegionGrid,
        server: Server | None = None,
    ) -> None:
        self.name = name
        self.region_id = region_id
        self.grid = grid
        self.server = server or Server()
        self.ipc = IpcClient(self.name)
        self._relay_tasks: dict[int, asyncio.Task] = {}
        self._inbound_task: asyncio.Task | None = None
        self._boundary_task: asyncio.Task | None = None
        self._running = False

    async def start(self, hub_host: str, hub_port: int) -> None:
        self.server.global_chat_bus = self._publish_global_chat
        topics = {
            topic_for_worker(self.name),
            topic_for_worker(GATEWAY_NAME),
            *(topic_for_zone(n) for n in self.grid.neighbors(self.region_id)),
            topic_for_zone(self.region_id),
            "chat:global",
        }
        await self.ipc.connect(hub_host, hub_port, topics)
        self.server.start_ticking()
        self._running = True
        self._inbound_task = asyncio.create_task(self._inbound_loop())
        self._boundary_task = asyncio.create_task(self._boundary_loop())
        log.info(
            "worker %s owns region %d of %d", self.name, self.region_id, self.grid.count
        )

    async def stop(self) -> None:
        self._running = False
        tasks = [
            task
            for task in (
                self._inbound_task,
                self._boundary_task,
                *self._relay_tasks.values(),
                self.server._tick_task,
                self.server._role_seed_task,
            )
            if task is not None
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=1.0)
            if done:
                await asyncio.gather(*done, return_exceptions=True)
            if pending:
                log.warning("worker %s shutdown left %d task(s) cancelling", self.name, len(pending))
        self._relay_tasks.clear()
        await self.ipc.close()

    # -- attach / detach ---------------------------------------------------

    async def attach(self, player_id: uuid.UUID, username: str) -> int:
        """A gateway-authenticated player joins this worker. The welcome
        announce flows back through the relay like any other message --
        the gateway doesn't special-case it."""
        connection = QueuedConnection()
        entity = await self.server._open_session(player_id, username, connection)
        # Same welcome the TCP path sends -- clients key their first
        # entity_id/position off it.
        connection.queue.put_nowait(self.server._welcome_announce(entity))
        self._relay_tasks[entity.entity_id] = asyncio.create_task(
            self._relay(entity.entity_id, connection)
        )
        log.info(
            "worker %s attached %s as entity %d", self.name, username, entity.entity_id
        )
        return entity.entity_id

    async def _relay(self, entity_id: int, connection: Connection) -> None:
        """Relay keyed by PLAYER id, not entity id: entity ids are
        per-worker sequences and change at every handoff, while the
        gateway's client socket doesn't move."""
        player_id = ""
        while not connection.closed:
            entity = self.server.world.entities.get(entity_id)
            if entity is not None and entity.player_id:
                player_id = entity.player_id
            try:
                message = await asyncio.wait_for(connection.queue.get(), timeout=1.0)
            except TimeoutError:
                continue
            await self.ipc.publish(
                topic_for_worker(GATEWAY_NAME),
                {"player_id": player_id, "message": encode_game_message(message)},
            )

    def drop_entity(self, entity_id: int) -> None:
        """The end of a locally-owned session (handoff out, gateway lost
        the client, kick). The full `_close_session` cleanup runs so
        squads/vehicles/caches can't leak."""
        task = self._relay_tasks.pop(entity_id, None)
        if task is not None:
            task.cancel()
        asyncio.create_task(self.server._close_session(entity_id))

    # -- loops -------------------------------------------------------------

    async def _inbound_loop(self) -> None:
        while self._running:
            payload = await self.ipc.receive()
            if payload is None:
                await asyncio.sleep(0.05)
                continue
            try:
                await self._dispatch(payload)
            except Exception:
                log.exception("worker %s failed to handle %s", self.name, payload.get("type"))

    async def _dispatch(self, payload: dict) -> None:
        kind = payload.get("type")
        if kind == "intent":
            entity = self.server.entity_for_player(payload["player_id"])
            intent = decode_game_message(payload["message"])
            if entity is not None and isinstance(intent, Intent):
                await self.server.handle_intent(entity.entity_id, intent)
        elif kind == "attach":
            await self.attach(uuid.UUID(payload["player_id"]), payload["username"])
        elif kind == "handoff_in":
            await self._accept_handoff(payload)
        elif kind == "ghost":
            self._upsert_ghost(payload["entity"])
        elif kind == "global_chat":
            message = decode_game_message(payload["message"])
            if isinstance(message, Announce):
                await self.server._deliver_global_chat(payload["channel"], message)
        elif kind == "client_lost":
            entity = self.server.entity_for_player(payload["player_id"])
            if entity is not None:
                self.drop_entity(entity.entity_id)

    async def _accept_handoff(self, payload: dict) -> None:
        """Instantiate a migrated player: spawn at their exact position
        (no respawn screen, no teleport announcement -- the handoff must
        be invisible), then let the normal relay carry them."""
        connection = QueuedConnection()
        entity = await self.server._open_session(
            uuid.UUID(payload["player_id"]), payload["username"], connection
        )
        entity.x = float(payload["x"])
        entity.y = float(payload["y"])
        entity.facing = float(payload.get("facing", 0.0))
        entity.hp = float(payload.get("hp", entity.hp))
        self._relay_tasks[entity.entity_id] = asyncio.create_task(
            self._relay(entity.entity_id, connection)
        )
        log.info(
            "worker %s accepted handoff of %s (entity %d)",
            self.name,
            payload["username"],
            entity.entity_id,
        )

    async def _publish_global_chat(self, channel: str, announce: Announce) -> None:
        await self.ipc.publish(
            TOPIC_CHAT_GLOBAL,
            {
                "type": "global_chat",
                "channel": channel,
                "message": encode_game_message(announce),
            },
        )

    def _upsert_ghost(self, state: dict) -> None:
        """A neighbor's boundary-band entity, materialized read-only so
        interest and audio see across the seam (3.4). Ghosts are never
        sent intents; damage meant for them is the owner worker's
        business."""
        entity_id = f"ghost:{state.get('id')}:{state.get('owner')}"
        self.server.ghost_states[entity_id] = state

    async def _boundary_loop(self) -> None:
        while self._running:
            await asyncio.sleep(HANDOFF_CHECK_S)
            try:
                await self._check_boundaries()
            except Exception:
                log.exception("worker %s boundary check failed", self.name)

    async def _check_boundaries(self) -> None:
        """Handoff out (3.3) + ghost publish (3.4) in one pass."""
        handoffs: list[tuple[int, dict]] = []
        band = self.grid.boundary_band(self.region_id, GHOST_BAND)
        for entity in list(self.server.world.entities.values()):
            if entity.entity_id not in self._relay_tasks:
                continue  # still mid-_open_session (DB retries await inside):
                # its position is the spawn point, not the player's -- a
                # handoff here would bounce them back across the seam
            owner_region = self.grid.region_for(entity.x, entity.y)
            if owner_region != self.region_id and entity.player_id:
                state = {
                    "type": "handoff_in",
                    "player_id": entity.player_id,
                    "username": entity.username,
                    "x": entity.x,
                    "y": entity.y,
                    "facing": entity.facing,
                    "hp": entity.hp,
                }
                handoffs.append((entity.entity_id, state))
                await self.ipc.publish(
                    topic_for_worker(worker_name_for_region(owner_region)), state
                )
            elif band.contains(entity.x, entity.y):
                # tell the neighbors about our seam entities (3.4)
                await self.ipc.publish(
                    topic_for_zone(owner_region),
                    {
                        "type": "ghost",
                        "entity": {
                            "id": entity.entity_id,
                            "owner": self.name,
                            "x": entity.x,
                            "y": entity.y,
                            "username": entity.username,
                        },
                    },
                )
        for entity_id, _state in handoffs:
            self.drop_entity(entity_id)


def worker_name_for_region(region_id: int) -> str:
    return f"zone{region_id}"
