"""Single zone-worker server (§3, §9 milestone 1; auth per Phase 0.5/0.6;
world sim per Phase 1.3).

No gateway/sharding yet -- one process owns the whole world. A client must
register or log in (against Postgres) before it gets an entity; once
authenticated, intents are applied (with map-aware collision, staircase
auto-climb, gravity/falling, and a per-tick movement budget as an
anti-cheat sanity check) and a full world snapshot plus discrete events
(currently: footsteps) is broadcast at a fixed tick rate.
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from pathlib import Path

from iron_front.common.mapformat import parse_map_file
from iron_front.common.protocol import Announce, Intent, StateDelta, encode, read_message
from iron_front.server.db.repo.players import PlayerRepo, UsernameTakenError
from iron_front.server.db.repo.sessions import SessionRepo
from iron_front.server.db.session import async_session
from iron_front.server.entity import World
from iron_front.server.interest import InterestGrid

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.server")

TICK_HZ = 20
HOST = "0.0.0.0"
PORT = 8765

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MAP_PATH = REPO_ROOT / "content" / "maps" / "proving_ground.map"
MAP_PATH = Path(os.environ.get("IRON_FRONT_MAP_PATH", DEFAULT_MAP_PATH))


class Server:
    def __init__(self, map_path: Path = MAP_PATH) -> None:
        self.world = World(map_data=parse_map_file(str(map_path)))
        self.clients: dict[int, asyncio.StreamWriter] = {}
        self.interest = InterestGrid()
        self._pending_events: list[dict] = []
        self._tick_task: asyncio.Task | None = None

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> uuid.UUID | None:
        """Wait for a register/login intent; returns the player id on success."""
        while True:
            message = await read_message(reader)
            if message is None or not isinstance(message, Intent):
                return None
            if message.kind not in ("register", "login"):
                continue

            username = message.data.get("username", "")
            password = message.data.get("password", "")
            async with async_session() as session:
                repo = PlayerRepo(session)
                if message.kind == "register":
                    email = message.data.get("email", "")
                    try:
                        player = await repo.create(username, email, password)
                    except UsernameTakenError:
                        writer.write(encode(Announce(kind="auth_error", text="username taken")))
                        await writer.drain()
                        continue
                else:
                    player = await repo.authenticate(username, password)
                    if player is None:
                        writer.write(
                            encode(Announce(kind="auth_error", text="invalid credentials"))
                        )
                        await writer.drain()
                        continue
                await SessionRepo(session).start(player.id)
            return player.id

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        player_id = await self._authenticate(reader, writer)
        if player_id is None:
            writer.close()
            return

        entity = self.world.spawn(player_id=str(player_id))
        self.clients[entity.entity_id] = writer
        log.info("player %s connected from %s as entity %d", player_id, peer, entity.entity_id)
        writer.write(
            encode(
                Announce(
                    kind="welcome",
                    data={
                        "entity_id": entity.entity_id,
                        "x": entity.x,
                        "y": entity.y,
                        "z": entity.z,
                    },
                )
            )
        )
        await writer.drain()

        try:
            while True:
                message = await read_message(reader)
                if message is None:
                    break
                if isinstance(message, Intent):
                    self.handle_intent(entity.entity_id, message)
        except (ConnectionResetError, asyncio.IncompleteReadError):
            pass
        finally:
            log.info("client disconnected: entity %d", entity.entity_id)
            self.world.despawn(entity.entity_id)
            del self.clients[entity.entity_id]
            writer.close()

    def handle_intent(self, entity_id: int, intent: Intent) -> None:
        if intent.kind == "move":
            result = self.world.apply_move(
                entity_id, intent.data.get("dx", 0.0), intent.data.get("dy", 0.0)
            )
            if result.moved and result.tiletype is not None:
                self._pending_events.append(
                    {"type": "footstep", "entity_id": entity_id, "tiletype": result.tiletype}
                )
        elif intent.kind == "turn":
            entity = self.world.entities.get(entity_id)
            if entity is not None:
                entity.facing = float(intent.data.get("facing", entity.facing)) % 360
        elif intent.kind == "jump":
            self.world.start_jump(entity_id)

    async def tick_loop(self) -> None:
        interval = 1 / TICK_HZ
        while True:
            await asyncio.sleep(interval)
            self.world.gravity_tick(interval)
            self.world.reset_tick_budgets()
            events, self._pending_events = self._pending_events, []
            if not self.clients:
                continue

            self.interest.rebuild(self.world.entities.values())
            for viewer_id, writer in list(self.clients.items()):
                viewer = self.world.entities.get(viewer_id)
                if viewer is None:
                    continue
                visible = self.interest.visible_to(viewer)
                visible_ids = {e.entity_id for e in visible}
                state = StateDelta(
                    entities=[e.to_state() for e in visible],
                    events=[ev for ev in events if ev.get("entity_id") in visible_ids],
                )
                writer.write(encode(state))
                await writer.drain()

    async def start(self, host: str = HOST, port: int = PORT) -> asyncio.Server:
        """Bind and start listening/ticking without blocking (used by tests)."""
        server = await asyncio.start_server(self.handle_client, host, port)
        bound_port = server.sockets[0].getsockname()[1]
        log.info("listening on %s:%d, map %s", host, bound_port, self.world.map_data.name)
        self._tick_task = asyncio.create_task(self.tick_loop())
        return server

    async def stop(self, server: asyncio.Server) -> None:
        if self._tick_task is not None:
            self._tick_task.cancel()
        server.close()
        await server.wait_closed()

    async def run(self, host: str = HOST, port: int = PORT) -> None:
        server = await self.start(host, port)
        async with server:
            await server.serve_forever()


def main() -> None:
    asyncio.run(Server().run())


if __name__ == "__main__":
    main()
