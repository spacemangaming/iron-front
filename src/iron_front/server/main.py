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
import time
import uuid
from pathlib import Path

from iron_front.common.crypto import (
    SecureChannel,
    generate_keypair,
    perform_handshake,
    read_secure_message,
    send_secure_message,
)
from iron_front.common.mapformat import parse_map_file
from iron_front.common.protocol import Announce, Intent, StateDelta
from iron_front.server.combat.damage import apply_damage, respawn
from iron_front.server.combat.weapon import WeaponState, load_weapon_config, resolve_hitscan
from iron_front.server.db.repo.players import PlayerRepo, UsernameTakenError
from iron_front.server.db.repo.sessions import SessionRepo
from iron_front.server.db.repo.stats import StatsRepo
from iron_front.server.db.session import async_session
from iron_front.server.entity import EntityState, World
from iron_front.server.interest import InterestGrid

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.server")

TICK_HZ = 20
HOST = "0.0.0.0"
PORT = 8765
RESPAWN_DELAY_SECONDS = 3.0

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MAP_PATH = REPO_ROOT / "content" / "maps" / "proving_ground.map"
MAP_PATH = Path(os.environ.get("IRON_FRONT_MAP_PATH", DEFAULT_MAP_PATH))
DEFAULT_WEAPON_PATH = REPO_ROOT / "content" / "weapons" / "grenner_p9.json"
WEAPON_PATH = Path(os.environ.get("IRON_FRONT_WEAPON_PATH", DEFAULT_WEAPON_PATH))


class Server:
    def __init__(
        self,
        map_path: Path = MAP_PATH,
        weapon_path: Path = WEAPON_PATH,
        respawn_delay: float = RESPAWN_DELAY_SECONDS,
    ) -> None:
        self.respawn_delay = respawn_delay
        self.world = World(map_data=parse_map_file(str(map_path)))
        self.default_weapon = load_weapon_config(str(weapon_path))
        self.weapon_states: dict[int, WeaponState] = {}
        self.clients: dict[int, tuple[asyncio.StreamWriter, SecureChannel]] = {}
        self.interest = InterestGrid()
        self._pending_events: list[dict] = []
        self._tick_task: asyncio.Task | None = None

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, channel: SecureChannel
    ) -> uuid.UUID | None:
        """Wait for a register/login intent; returns the player id on success."""
        while True:
            message = await read_secure_message(reader, channel)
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
                        await send_secure_message(
                            writer, Announce(kind="auth_error", text="username taken"), channel
                        )
                        continue
                else:
                    player = await repo.authenticate(username, password)
                    if player is None:
                        await send_secure_message(
                            writer,
                            Announce(kind="auth_error", text="invalid credentials"),
                            channel,
                        )
                        continue
                await SessionRepo(session).start(player.id)
            return player.id

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        # Handshake first, before any protocol message -- register/login
        # intents carry passwords, so auth itself must be encrypted too.
        channel = await perform_handshake(reader, writer, generate_keypair())

        player_id = await self._authenticate(reader, writer, channel)
        if player_id is None:
            writer.close()
            return

        entity = self.world.spawn(player_id=str(player_id))
        self.weapon_states[entity.entity_id] = WeaponState(config=self.default_weapon)
        self.clients[entity.entity_id] = (writer, channel)
        log.info("player %s connected from %s as entity %d", player_id, peer, entity.entity_id)
        await send_secure_message(
            writer,
            Announce(
                kind="welcome",
                data={
                    "entity_id": entity.entity_id,
                    "x": entity.x,
                    "y": entity.y,
                    "z": entity.z,
                },
            ),
            channel,
        )

        try:
            while True:
                message = await read_secure_message(reader, channel)
                if message is None:
                    break
                if isinstance(message, Intent):
                    self.handle_intent(entity.entity_id, message)
        except (ConnectionResetError, asyncio.IncompleteReadError):
            pass
        finally:
            log.info("client disconnected: entity %d", entity.entity_id)
            self.world.despawn(entity.entity_id)
            self.weapon_states.pop(entity.entity_id, None)
            del self.clients[entity.entity_id]
            writer.close()

    def handle_intent(self, entity_id: int, intent: Intent) -> None:
        if intent.kind == "move":
            result = self.world.apply_move(
                entity_id,
                intent.data.get("dx", 0.0),
                intent.data.get("dy", 0.0),
                sprint=bool(intent.data.get("sprint", False)),
            )
            if result.footstep and result.tiletype is not None:
                self._pending_events.append(
                    {"type": "footstep", "entity_id": entity_id, "tiletype": result.tiletype}
                )
        elif intent.kind == "turn":
            entity = self.world.entities.get(entity_id)
            if entity is not None:
                entity.facing = float(intent.data.get("facing", entity.facing)) % 360
        elif intent.kind == "jump":
            self.world.start_jump(entity_id)
        elif intent.kind == "fire":
            self._handle_fire(entity_id)

    def _handle_fire(self, entity_id: int) -> None:
        shooter = self.world.entities.get(entity_id)
        weapon_state = self.weapon_states.get(entity_id)
        if shooter is None or weapon_state is None or shooter.state is not EntityState.ALIVE:
            return
        now = time.monotonic()
        if not weapon_state.can_fire(now):
            return
        weapon_state.consume_shot(now)
        self._pending_events.append(
            {
                "type": "shot_fired",
                "entity_id": entity_id,
                "weapon_id": self.default_weapon.weapon_id,
            }
        )

        target, damage = resolve_hitscan(
            shooter, list(self.world.entities.values()), self.default_weapon, self.world.map_data
        )
        if target is None:
            return

        result = apply_damage(target, damage)
        self._pending_events.append(
            {
                "type": "damage",
                "entity_id": target.entity_id,
                "shooter_id": entity_id,
                "damage": damage,
                "hp": target.hp,
            }
        )
        if result.killed:
            target.respawn_at = time.monotonic() + self.respawn_delay
            self._pending_events.append(
                {"type": "death", "entity_id": target.entity_id, "killer_id": entity_id}
            )
            if shooter.player_id and target.player_id:
                asyncio.create_task(
                    self._record_kill_stats(shooter.player_id, target.player_id)
                )

    async def _record_kill_stats(self, killer_player_id: str, victim_player_id: str) -> None:
        async with async_session() as session:
            stats = StatsRepo(session)
            await stats.record_kill(uuid.UUID(killer_player_id))
            await stats.record_death(uuid.UUID(victim_player_id))

    def _process_respawns(self) -> None:
        now = time.monotonic()
        for entity in self.world.entities.values():
            if (
                entity.state is EntityState.DEAD
                and entity.respawn_at is not None
                and now >= entity.respawn_at
            ):
                respawn(self.world, entity)
                entity.respawn_at = None
                self._pending_events.append({"type": "respawn", "entity_id": entity.entity_id})

    async def tick_loop(self) -> None:
        interval = 1 / TICK_HZ
        while True:
            await asyncio.sleep(interval)
            self.world.gravity_tick(interval)
            self.world.reset_tick_budgets()
            self._process_respawns()
            events, self._pending_events = self._pending_events, []
            if not self.clients:
                continue

            self.interest.rebuild(self.world.entities.values())
            for viewer_id, (writer, channel) in list(self.clients.items()):
                viewer = self.world.entities.get(viewer_id)
                if viewer is None:
                    continue
                visible = self.interest.visible_to(viewer)
                visible_ids = {e.entity_id for e in visible}
                state = StateDelta(
                    entities=[e.to_state() for e in visible],
                    events=[ev for ev in events if ev.get("entity_id") in visible_ids],
                )
                await send_secure_message(writer, state, channel)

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
