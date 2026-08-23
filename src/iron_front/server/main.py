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

from iron_front.common.chat import (
    DEFAULT_CHANNEL,
    LANGUAGE_CHANNELS,
    recipients_for_map_chat,
    resolve_channel,
)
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
from iron_front.server.combat.weapon import WeaponState, resolve_hitscan
from iron_front.server.content.loader import DEFAULT_CONTENT_DIR, ContentRegistry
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
CONTENT_DIR = Path(os.environ.get("IRON_FRONT_CONTENT_DIR", DEFAULT_CONTENT_DIR))
DEFAULT_WEAPON_ID = os.environ.get("IRON_FRONT_DEFAULT_WEAPON", "grenner_p9")


class Server:
    def __init__(
        self,
        map_path: Path = MAP_PATH,
        content_dir: Path = CONTENT_DIR,
        default_weapon_id: str = DEFAULT_WEAPON_ID,
        respawn_delay: float = RESPAWN_DELAY_SECONDS,
    ) -> None:
        self.respawn_delay = respawn_delay
        self.world = World(map_data=parse_map_file(str(map_path)))
        # Validates the whole roster at startup (Phase 2.1) -- a bad
        # content file must fail here, not mid-fight.
        self.content = ContentRegistry.load(content_dir)
        self.default_weapon = self.content.weapon(default_weapon_id)
        self.weapon_states: dict[int, WeaponState] = {}
        self.clients: dict[int, tuple[asyncio.StreamWriter, SecureChannel]] = {}
        self.chat_channels: dict[int, str] = {}
        self.interest = InterestGrid()
        self._pending_events: list[dict] = []
        self._tick_task: asyncio.Task | None = None
        self.started_at = time.monotonic()

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, channel: SecureChannel
    ) -> tuple[uuid.UUID, str] | None:
        """Wait for a register/login intent; returns (player id, username)
        on success."""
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
            return player.id, player.username

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        # Handshake first, before any protocol message -- register/login
        # intents carry passwords, so auth itself must be encrypted too.
        channel = await perform_handshake(reader, writer, generate_keypair())

        auth_result = await self._authenticate(reader, writer, channel)
        if auth_result is None:
            writer.close()
            return
        player_id, username = auth_result

        entity = self.world.spawn(player_id=str(player_id), username=username)
        self.weapon_states[entity.entity_id] = WeaponState(config=self.default_weapon)
        self.clients[entity.entity_id] = (writer, channel)
        self.chat_channels[entity.entity_id] = DEFAULT_CHANNEL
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
                    try:
                        await self.handle_intent(entity.entity_id, message)
                    except Exception:
                        # One bad intent shouldn't take the whole connection
                        # down -- this used to propagate straight out of
                        # handle_client, silently ending the read loop.
                        log.exception(
                            "unhandled error processing %s intent from entity %d",
                            message.kind,
                            entity.entity_id,
                        )
        except (ConnectionResetError, asyncio.IncompleteReadError):
            pass
        finally:
            log.info("client disconnected: entity %d", entity.entity_id)
            self.world.despawn(entity.entity_id)
            self.weapon_states.pop(entity.entity_id, None)
            self.chat_channels.pop(entity.entity_id, None)
            del self.clients[entity.entity_id]
            writer.close()

    async def handle_intent(self, entity_id: int, intent: Intent) -> None:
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
        elif intent.kind == "chat":
            await self._handle_chat(entity_id, intent)
        elif intent.kind == "online_players":
            await self._handle_online_players(entity_id)
        elif intent.kind == "server_uptime":
            await self._handle_server_uptime(entity_id)
        elif intent.kind == "ping":
            await self._handle_ping(entity_id, intent)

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

    # -- chat/social (Phase 1.13) ------------------------------------

    async def _send_announce(self, entity_id: int, announce: Announce) -> None:
        client = self.clients.get(entity_id)
        if client is None:
            return
        writer, channel = client
        try:
            await send_secure_message(writer, announce, channel)
        except (ConnectionResetError, OSError):
            pass

    def _entity_id_for_username(self, username: str) -> int | None:
        target = username.strip().lower()
        if not target:
            return None
        for entity in self.world.entities.values():
            if (entity.username or "").lower() == target:
                return entity.entity_id
        return None

    async def _handle_chat(self, entity_id: int, intent: Intent) -> None:
        sender = self.world.entities.get(entity_id)
        if sender is None:
            return
        text = str(intent.data.get("text", "")).strip()
        if not text:
            return
        sender_name = sender.username or f"player{entity_id}"
        scope = intent.data.get("scope")

        if scope == "global":
            requested = intent.data.get("channel")
            channel = (
                resolve_channel(requested)
                if requested
                else self.chat_channels.get(entity_id, DEFAULT_CHANNEL)
            )
            if channel is None:
                await self._send_announce(
                    entity_id,
                    Announce(kind="chat_error", text=f"Unknown language channel: {requested}"),
                )
                return
            self.chat_channels[entity_id] = channel
            label = LANGUAGE_CHANNELS[channel]
            announce = Announce(
                kind="chat",
                text=f"Global ({label}) {sender_name}: {text}",
                data={
                    "scope": "global",
                    "channel": channel,
                    "sender": sender_name,
                    "sender_id": entity_id,
                },
            )
            for recipient_id, recipient_channel in list(self.chat_channels.items()):
                if recipient_channel == channel:
                    await self._send_announce(recipient_id, announce)

        elif scope == "map":
            announce = Announce(
                kind="chat",
                text=f"Map {sender_name}: {text}",
                data={"scope": "map", "sender": sender_name, "sender_id": entity_id},
            )
            for recipient_id in recipients_for_map_chat(self.world.entities, entity_id):
                await self._send_announce(recipient_id, announce)

        elif scope == "private":
            target_name = str(intent.data.get("target", "")).strip()
            target_id = self._entity_id_for_username(target_name)
            if target_id is None:
                await self._send_announce(
                    entity_id, Announce(kind="chat_error", text=f"{target_name} is not online.")
                )
                return
            await self._send_announce(
                target_id,
                Announce(
                    kind="chat",
                    text=f"Private from {sender_name}: {text}",
                    data={"scope": "private", "sender": sender_name, "sender_id": entity_id},
                ),
            )
            if target_id != entity_id:
                await self._send_announce(
                    entity_id,
                    Announce(
                        kind="chat",
                        text=f"Private to {target_name}: {text}",
                        data={"scope": "private", "sender": sender_name, "target": target_name},
                    ),
                )

    async def _handle_online_players(self, entity_id: int) -> None:
        names = sorted(e.username or f"player{e.entity_id}" for e in self.world.entities.values())
        text = (
            f"{len(names)} players online: {', '.join(names)}"
            if names
            else "No players online."
        )
        await self._send_announce(
            entity_id,
            Announce(kind="online_players", text=text, data={"count": len(names), "names": names}),
        )

    async def _handle_server_uptime(self, entity_id: int) -> None:
        seconds = time.monotonic() - self.started_at
        minutes, secs = divmod(int(seconds), 60)
        hours, minutes = divmod(minutes, 60)
        text = f"Server uptime: {hours} hours, {minutes} minutes, {secs} seconds."
        await self._send_announce(
            entity_id, Announce(kind="server_uptime", text=text, data={"seconds": seconds})
        )

    async def _handle_ping(self, entity_id: int, intent: Intent) -> None:
        await self._send_announce(
            entity_id, Announce(kind="pong", data={"sent_at": intent.data.get("sent_at")})
        )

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
