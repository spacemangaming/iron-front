"""Single zone-worker server (§3, §9 milestone 1).

No gateway/sharding yet -- one process owns the whole world. Accepts TCP
connections, spawns an entity per client, applies move intents, and
broadcasts a full world snapshot at a fixed tick rate.
"""
from __future__ import annotations

import asyncio
import logging

from iron_front.common.protocol import Announce, Intent, StateDelta, encode, read_message
from iron_front.server.entity import World

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.server")

TICK_HZ = 20
HOST = "0.0.0.0"
PORT = 8765


class Server:
    def __init__(self) -> None:
        self.world = World()
        self.clients: dict[int, asyncio.StreamWriter] = {}

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        entity = self.world.spawn()
        self.clients[entity.entity_id] = writer
        peer = writer.get_extra_info("peername")
        log.info("client connected from %s as entity %d", peer, entity.entity_id)
        writer.write(encode(Announce(kind="welcome", data={"entity_id": entity.entity_id})))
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
            self.world.apply_move(
                entity_id, intent.data.get("dx", 0.0), intent.data.get("dy", 0.0)
            )

    async def tick_loop(self) -> None:
        interval = 1 / TICK_HZ
        while True:
            await asyncio.sleep(interval)
            if not self.clients:
                continue
            state = encode(StateDelta(entities=self.world.snapshot()))
            for writer in list(self.clients.values()):
                writer.write(state)
                await writer.drain()

    async def run(self) -> None:
        server = await asyncio.start_server(self.handle_client, HOST, PORT)
        log.info("listening on %s:%d", HOST, PORT)
        asyncio.create_task(self.tick_loop())
        async with server:
            await server.serve_forever()


def main() -> None:
    asyncio.run(Server().run())


if __name__ == "__main__":
    main()
