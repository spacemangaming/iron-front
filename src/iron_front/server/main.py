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
import dataclasses
import datetime
import json
import logging
import os
import random
import re
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import ClassVar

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
from iron_front.common.ranks import promotion_message
from iron_front.common.rotation import clock_position, get_2d_distance
from iron_front.common.smoke import SmokeCloud
from iron_front.server.combat.behavior import WeaponBehavior, behavior_for
from iron_front.server.combat.damage import apply_damage, respawn, vehicles_in_blast
from iron_front.server.combat.projectile import DeployableSim, ProjectileSim
from iron_front.server.combat.weapon import WeaponConfig, WeaponState, resolve_hitscan
from iron_front.server.content.loader import (
    CONSUMABLE_CATEGORIES,
    DEFAULT_CONTENT_DIR,
    AttachmentDef,
    ContentError,
    ContentRegistry,
    validate_vehicle_data,
    validate_weapon_data,
)
from iron_front.server.db.models import Player
from iron_front.server.db.repo.inventory import InventoryRepo
from iron_front.server.db.repo.players import PlayerRepo, UsernameTakenError
from iron_front.server.db.repo.sessions import SessionRepo
from iron_front.server.db.repo.skills import PlayerSkillRepo
from iron_front.server.db.repo.staff import StaffRepo
from iron_front.server.db.repo.stats import StatsRepo
from iron_front.server.db.session import async_session
from iron_front.server.entity import Entity, EntityState, World
from iron_front.server.interest import InterestGrid
from iron_front.server.inventory import Inventory
from iron_front.server.loot import LootPile, LootSim
from iron_front.server.skills import (
    SkillsConfig,
    SkillSet,
    activate,
    additive_bonus,
    effect_description,
    passive_multiplier,
    points_available,
)
from iron_front.server.squads import LeaveOutcome, SquadError, SquadManager
from iron_front.server.staff import PERMISSIONS, StaffProfile, effective_permissions
from iron_front.server.transport import Connection, SecureTcpConnection
from iron_front.server.updater import ServerUpdateConfig, run_server_update_flow
from iron_front.server.vehicle import VehicleSim

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.server")

TICK_HZ = 20
DELTA_MAX_ENTITIES = 48
"""Per-viewer cap on entities in one delta (Phase 3.5): past this many
visible entities, the nearest DELTA_MAX_ENTITIES go out now and the
overflow is deferred a tick (their cache slot is poisoned so the next
tick re-sends them) -- the audio feed can't use more than a few dozen
anyway, and the byte budget per viewer is what bounds the worker."""
DELTA_HEARTBEAT_S = 1.0
"""Idle suppression means a quiet viewer gets NO deltas at all; this
forces a full refresh at least once a second, so a dropped packet
self-heals and the client's entity map can't drift from the truth for
long."""
HOST = "0.0.0.0"
PORT = 8765
RESPAWN_DELAY_SECONDS = 3.0
ATTACHMENT_KEY_SEPARATOR = "@"
SILENCED_HEARING_RANGE = 15.0
CHAT_RATE_LIMIT_SECONDS = 1.0
"""One message per second (ZHA's chattimer rule) -- the only chat
anti-spam a 20 Hz game needs; faster than that is a flood, slower is
conversation."""
CHAT_MAX_LENGTH = 300
"""Characters. ZHA allowed 2000; this is a spoken game -- a 2000-character
chat message read aloud is a denial-of-service attack on the listener."""
OWNER_USERNAMES: frozenset[str] = frozenset(
    u.strip() for u in os.environ.get("IRON_FRONT_OWNER_USERNAMES", "").split(",") if u.strip()
)
"""Bootstrap for the first staff account (§5.1): these usernames log in
as Owner regardless of their DB role. Env-set once at first boot, the
role is then assigned persistently with /setrole -- the env var is the
match, not the wood."""
REPORT_CONTEXT_CHAT_LINES = 5
REPORT_CONTEXT_BUFFER_SIZE = 200
SILENCED_HEARING_RANGE = 15.0
"""World units. A suppressed gunshot is only broadcast to clients within
this radius -- the attachment trades reach of the *sound*, which for an
audio-first game is reach, period."""
VEHICLE_ENTER_RANGE = 4.0
"""World units. Close enough that "walk up to it" is unambiguous -- no
separate interact key, entering reuses whatever's already at hand."""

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
        self.rank_ladder = self.content.ranks
        self.kill_xp = self.content.kill_xp
        # Per-connection stat caches (Phase 4.1), seeded from Postgres at
        # login so the stats hotkey never waits on a query mid-fight, and
        # kept current in-memory as kills/deaths/XP happen. Persistence is
        # the async fire-and-forget path in _record_kill_stats; a crash
        # before the write lands loses at most one kill's worth of stat.
        self.player_kills: dict[int, int] = {}
        self.player_deaths: dict[int, int] = {}
        self.player_xp: dict[int, int] = {}
        self.weapon_states: dict[int, WeaponState] = {}
        self.projectiles = ProjectileSim()
        self.deployables = DeployableSim()
        self.vehicles = VehicleSim()
        self._spawn_map_vehicles()
        self.smoke: list[SmokeCloud] = []
        self._next_cloud_id = 1
        self.squads = SquadManager()
        # Error messages speak player names, not entity ids -- the
        # manager only phrases refusals, the server owns the roster.
        self.squads.set_name_lookup(self._entity_display_name)
        # Phase 4.2: consumable kits + world loot. Loadout selection is
        # per-connection (spawn outfit), not persisted -- §6 keeps the
        # roster open, so there's nothing here to own or unlock.
        self.inventories: dict[int, Inventory] = {}
        self.loadout_of: dict[int, str] = {}
        self.skill_sets: dict[int, SkillSet] = {}
        """Per-connection skill cache (Phase 4.4), seeded from Postgres at
        login like the 4.1 stat caches -- purchases are durable, cooldowns
        are not (they die with the session, honestly)."""
        self.attachments_of: dict[int, dict[str, set[str]]] = {}
        """entity_id -> weapon_id -> owned attachment ids (Phase 4.5),
        seeded from the inventory table's "<attachment>@<weapon>" rows at
        login. Attachments are account property: they survive reconnects
        and apply every time that weapon is equipped."""
        self.lootsim: LootSim | None = None
        if self.content.loot is not None:
            self.lootsim = LootSim(self.content.loot, self._loot_spawn_position)
        self.clients: dict[int, Connection] = {}
        self.chat_channels: dict[int, str] = {}
        self.chat_last_at: dict[int, float] = {}
        self.staff: dict[int, StaffProfile] = {}
        """Per-connection staff standing (Phase 5.1), resolved once at
        login -- mid-fight permission checks never touch the DB."""
        self.frozen: set[int] = set()
        self.invisible: set[int] = set()
        self.muted_until: dict[int, float] = {}
        """Timed mutes (cache of the bans_mutes row): movement and chat
        are the only things a mute gates, same philosophy as stun."""
        self.spectating: dict[int, int] = {}
        """viewer entity_id -> spectated entity_id (§5.4): the viewer's
        interest set becomes the target's, an audio first-person view."""
        self._chat_log: deque = deque(maxlen=REPORT_CONTEXT_BUFFER_SIZE)
        """Recent chat for report context (§5.6) -- (sender, scope, text,
        monotonic). Memory-only, newest last."""
        self.interest = InterestGrid()
        self._pending_events: list[dict] = []
        self._tick_task: asyncio.Task | None = None
        self._role_seed_task: asyncio.Task | None = None
        self.global_chat_bus: Callable[[str, Announce], Awaitable[None]] | None = None
        """Set by a zone worker: global chat also goes to the other
        workers over the bus. The hub never echoes a publish back to
        its sender, so the origin worker still delivers its own players
        directly (see _emit_global_chat)."""
        self.ghost_states: dict[str, dict] = {}
        """Neighbor boundary-band entities (Phase 3.4), keyed
        "ghost:<id>:<owner>" -- read-only mirrors so interest/audio can
        see across a region seam. Not targetable: damage meant for a
        ghost is the owner worker's business."""
        self._delta_cache: dict[int, dict[int, tuple | None]] = {}
        """viewer_id -> {entity_id: last-sent state signature} (3.5).
        A None value poisons the slot: "sent long ago or deferred, send
        on the next tick whatever happens"."""
        self._delta_heartbeat: dict[int, float] = {}
        self._section_sigs: dict[tuple[int, str], tuple] = {}
        self.started_at = time.monotonic()

    def _equip_spawn_kit(self, entity_id: int) -> None:
        """Hand a spawning/respawning entity its loadout: the saved
        preset's first weapon plus its consumable seed. Falls back to
        IRON_FRONT_DEFAULT_WEAPON (pre-4.2 behavior) when no loadouts
        file ships or the saved preset vanished from a reloaded roster --
        a hot-reload that drops a preset must not strand a spawn."""
        loadout = None
        preset_id = self.loadout_of.get(entity_id)
        if preset_id is not None:
            loadout = self.content.loadouts.get(preset_id)
        if loadout is None:
            loadout = self.content.default_loadout()
            if loadout is not None:
                self.loadout_of[entity_id] = "default"
        weapon_id = loadout.weapons[0] if loadout is not None else self.default_weapon.weapon_id
        state = self._weapon_state_for(entity_id, weapon_id)
        if state is None:  # loadout names a weapon that left the roster
            state = WeaponState(config=self.default_weapon)
        self.weapon_states[entity_id] = state
        inventory = self.inventories.setdefault(entity_id, Inventory())
        if loadout is not None:
            starting = {
                item: count
                for item, count in loadout.throws
                if self.content.weapons.get(item) is not None
            }
        else:
            starting = {}
        # Grenade Knowledge (Phase 4.4): each level adds to every seeded
        # throwable -- a bonus you can hear in your own inventory readout.
        throw_bonus = int(self._skill_bonus(entity_id, "throw_count"))
        if throw_bonus and starting:
            starting = {
                item: count + throw_bonus
                for item, count in starting.items()
                if self.content.weapons.get(item) is not None
                and self.content.weapons[item].category == "throwable"
            }
        inventory.reseed(starting)

    def _loot_spawn_position(self) -> tuple[float, float, float] | None:
        """Where the next pile lands: a jittered spawn point with real
        ground under it (ground_height is None over walls/void). A few
        attempts, then give up -- the next interval tries again."""
        spawns = self.world.map_data.spawns
        if not spawns:
            return None
        for _ in range(8):
            spawn = self.world.map_data.spawns[
                random.randrange(len(spawns))
            ]
            x = spawn.x + random.uniform(-5.0, 5.0)
            y = spawn.y + random.uniform(-5.0, 5.0)
            z = self.world.ground_height(x, y)
            if z is not None:
                return (x, y, z)
        return None

    def _spawn_map_vehicles(self) -> None:
        """One Vehicle per `vehicle:` directive in the map, once at
        startup (Phase 2.4). Vehicles don't respawn on destruction in
        Tier 1 -- simplest behavior that still proves the mechanic."""
        for spawn in self.world.map_data.vehicle_spawns:
            config = self.content.vehicles.get(spawn.vehicle_id)
            if config is None:
                log.warning(
                    "map vehicle spawn references unknown vehicle %r, skipping",
                    spawn.vehicle_id,
                )
                continue
            mounted_weapon = None
            if config.mounted_weapon_id is not None:
                mounted_weapon = self.content.weapons.get(config.mounted_weapon_id)
            self.vehicles.spawn(config, spawn.x, spawn.y, spawn.z, mounted_weapon)

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, channel: SecureChannel
    ) -> tuple[uuid.UUID, str] | None:
        """Wait for a register/login intent; returns (player id, username)
        on success. An "appeal" intent is also accepted here -- a banned
        player can't log in, so appeals are filed at this prompt (§5.7)."""
        while True:
            message = await read_secure_message(reader, channel)
            if message is None or not isinstance(message, Intent):
                return None
            if message.kind == "appeal":
                await self._handle_preauth_appeal(message, writer, channel)
                continue
            if message.kind not in ("register", "login"):
                continue

            username = message.data.get("username", "")
            password = message.data.get("password", "")
            if (
                message.kind == "login"
                and os.environ.get("IRON_FRONT_LOADTEST_AUTH") == "1"
                and username.startswith("lt-")
            ):
                # Synthetic sessions for tools/loadtest.py: no password
                # check, no rows, deterministic id so a reconnecting
                # bot keeps its identity. Off unless the operator says
                # so -- never a silent fallback.
                return (
                    uuid.uuid5(uuid.NAMESPACE_URL, f"loadtest:{username}"),
                    str(username),
                )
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
                ban = await self._active_ban(player.id)
                if ban is not None:
                    # §5.2: a ban refuses login *with its reason* -- an
                    # unexplained refusal is indistinguishable from a
                    # broken server. The appeal path is named, not just
                    # implied (§5.7).
                    remaining = (
                        "permanently"
                        if ban.expires_at is None
                        else f"until {ban.expires_at:%Y-%m-%d %H:%M} UTC"
                    )
                    await send_secure_message(
                        writer,
                        Announce(
                            kind="banned",
                            text=(
                                f"You are banned {remaining}. Reason: {ban.reason}. "
                                "To appeal, send: appeal, then your message."
                            ),
                        ),
                        channel,
                    )
                    continue
                await SessionRepo(session).start(player.id)
            return player.id, player.username

    async def _active_ban(self, player_id: uuid.UUID):
        now = datetime.datetime.now(tz=datetime.UTC)
        try:
            async with async_session() as session:
                return await StaffRepo(session).active_ban_mute(player_id, "ban", now)
        except Exception:
            log.exception("ban check failed; allowing login open")
            return None

    async def _handle_preauth_appeal(
        self, message: Intent, writer: asyncio.StreamWriter, channel: SecureChannel
    ) -> None:
        text = str(message.data.get("text", "")).strip()
        username = str(message.data.get("username", "")).strip()
        if not username or len(text) < 10:
            await send_secure_message(
                writer,
                Announce(
                    kind="staff_error",
                    text="An appeal needs your username and at least 10 characters of text.",
                ),
                channel,
            )
            return
        try:
            async with async_session() as session:
                accepted = await StaffRepo(session).add_appeal(username, text)
        except Exception:
            log.exception("appeal persist failed")
            await send_secure_message(
                writer,
                Announce(kind="staff_error", text="Appeals are unavailable right now."),
                channel,
            )
            return
        reply = (
            "Appeal filed. An Admin+ will review it."
            if accepted
            else "You already have 3 pending appeals. Wait for a review."
        )
        await send_secure_message(writer, Announce(kind="staff", text=reply), channel)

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

        entity = await self._open_session(player_id, username, SecureTcpConnection(writer, channel))
        log.info("player %s connected from %s as entity %d", player_id, peer, entity.entity_id)
        await send_secure_message(writer, self._welcome_announce(entity), channel)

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
            await self._close_session(entity.entity_id)
            writer.close()

    def _welcome_announce(self, entity: Entity) -> Announce:
        current_xp = self.player_xp.get(entity.entity_id, 0)
        return Announce(
            kind="welcome",
            data={
                "entity_id": entity.entity_id,
                "x": entity.x,
                "y": entity.y,
                "z": entity.z,
                "xp": current_xp,
                "rank": (
                    self.rank_ladder.rank_for(current_xp).name
                    if self.rank_ladder is not None
                    else None
                ),
            },
        )

    async def _open_session(
        self, player_id: uuid.UUID, username: str, connection: Connection
    ) -> Entity:
        """Spawn, equip, seed caches, register the connection -- shared
        by the TCP accept path and zone-worker attach (Phase 3.2), so a
        worker-attached session is indistinguishable from a local one
        from the sim's point of view."""
        entity = self.world.spawn(player_id=str(player_id), username=username)
        self._equip_spawn_kit(entity.entity_id)
        self.clients[entity.entity_id] = connection
        self.chat_channels[entity.entity_id] = DEFAULT_CHANNEL
        await self._seed_session_stats(entity.entity_id, player_id)
        await self._seed_session_skills(entity.entity_id, player_id)
        await self._seed_session_attachments(entity.entity_id, player_id)
        await self._seed_staff_profile(entity.entity_id, player_id, username)
        return entity

    async def _close_session(self, entity_id: int) -> None:
        entity = self.world.entities.get(entity_id)
        if entity is not None:
            self._vacate_seat(entity)
        # Squad cleanup while the entity still exists (succession and
        # the goodbye need the roster's name), then despawn.
        try:
            departure = self.squads.remove_player(entity_id)
            if departure is not None:
                await self._announce_departure(departure)
        except Exception:
            log.exception("squad cleanup failed for entity %d", entity_id)
        self.world.despawn(entity_id)
        self._forget_entity(entity_id)
        self.clients.pop(entity_id, None)

    def entity_for_player(self, player_id: str) -> Entity | None:
        for entity in self.world.entities.values():
            if entity.player_id == player_id:
                return entity
        return None

    async def _emit_global_chat(self, channel: str, announce: Announce) -> None:
        await self._deliver_global_chat(channel, announce)
        if self.global_chat_bus is not None:
            await self.global_chat_bus(channel, announce)

    async def _deliver_global_chat(self, channel: str, announce: Announce) -> None:
        for recipient_id, recipient_channel in list(self.chat_channels.items()):
            if recipient_channel == channel:
                await self._send_announce(recipient_id, announce)

    def _forget_entity(self, entity_id: int) -> None:
        """Drop every per-connection cache for a departed player. One
        place so a new cache (4.1's stats, 4.2's inventory) can't be
        added to the disconnect path and silently leak."""
        self.weapon_states.pop(entity_id, None)
        self.chat_channels.pop(entity_id, None)
        self.player_kills.pop(entity_id, None)
        self.player_deaths.pop(entity_id, None)
        self.player_xp.pop(entity_id, None)
        self.inventories.pop(entity_id, None)
        self.loadout_of.pop(entity_id, None)
        self.skill_sets.pop(entity_id, None)
        self.attachments_of.pop(entity_id, None)
        self.chat_last_at.pop(entity_id, None)

    async def _seed_session_stats(self, entity_id: int, player_id: uuid.UUID) -> None:
        """Load persisted totals into the per-connection caches. A DB
        hiccup must not block spawning -- zeros just mean the stats hotkey
        reads low until the next write commits."""
        kills = deaths = xp = 0
        try:
            async with async_session() as session:
                stats = await StatsRepo(session).get(player_id)
                if stats is not None:
                    kills, deaths, xp = stats.kills, stats.deaths, stats.xp
        except Exception:
            log.exception("could not load stats for entity %d", entity_id)
        self.player_kills[entity_id] = kills
        self.player_deaths[entity_id] = deaths
        self.player_xp[entity_id] = xp

    COMBAT_INTENTS = frozenset(
        {
            "fire",
            "throw",
            "reload",
            "switch_weapon",
            "interact",
            "enter_vehicle",
            "exit_vehicle",
            "switch_seat",
        }
    )
    """Actions a stunned player can't take. Movement, turning and chat
    stay available deliberately -- a stun that also froze you in place
    would be indistinguishable from a disconnect, and stumbling away from
    where the flash went off is the counterplay."""

    async def handle_intent(self, entity_id: int, intent: Intent) -> None:
        if intent.kind in self.COMBAT_INTENTS:
            entity = self.world.entities.get(entity_id)
            if entity is not None and entity.is_stunned(time.monotonic()):
                return

        if intent.kind == "move":
            entity = self.world.entities.get(entity_id)
            if entity is not None and entity_id in self.frozen:
                # §5.2 freeze: movement refused, everything else stays
                # -- a frozen player can still hear and talk.
                return
            if entity is not None and entity.vehicle_id is not None:
                if entity.seat == "driver":
                    self.vehicles.drive(
                        entity.vehicle_id,
                        intent.data.get("dx", 0.0),
                        intent.data.get("dy", 0.0),
                        self.world,
                        dz=intent.data.get("dz", 0.0),
                    )
                return
            sprint_mult = self._skill_multiplier(entity_id, "sprint")
            result = self.world.apply_move(
                entity_id,
                intent.data.get("dx", 0.0),
                intent.data.get("dy", 0.0),
                sprint=bool(intent.data.get("sprint", False)),
                sprint_budget_multiplier=sprint_mult,
            )
            if result.footstep and result.tiletype is not None:
                self._pending_events.append(
                    {"type": "footstep", "entity_id": entity_id, "tiletype": result.tiletype}
                )
        elif intent.kind == "turn":
            entity = self.world.entities.get(entity_id)
            if entity is not None and entity.vehicle_id is not None:
                target_facing = float(intent.data.get("facing", entity.facing))
                if entity.seat == "driver":
                    self.vehicles.turn(entity.vehicle_id, target_facing, self.world)
                else:
                    vehicle = self.vehicles.vehicles.get(entity.vehicle_id)
                    if (
                        vehicle is not None
                        and vehicle.config.turreted
                        and entity.seat == vehicle.config.weapon_seat
                    ):
                        self.vehicles.turn_turret(entity.vehicle_id, target_facing, self.world)
                return
            if entity is not None:
                entity.facing = float(intent.data.get("facing", entity.facing)) % 360
        elif intent.kind == "jump":
            entity = self.world.entities.get(entity_id)
            if entity is not None and entity.vehicle_id is not None:
                return  # riding, not standing -- nothing to jump from
            self.world.start_jump(entity_id)
        elif intent.kind == "fire":
            await self._handle_fire(entity_id)
        elif intent.kind == "throw":
            await self._handle_fire(entity_id, thrown=True)
        elif intent.kind == "reload":
            self._handle_reload(entity_id)
        elif intent.kind == "switch_weapon":
            self._handle_switch_weapon(entity_id, intent)
        elif intent.kind == "interact":
            await self._handle_interact(entity_id)
        elif intent.kind == "enter_vehicle":
            self._handle_enter_vehicle(entity_id, intent)
        elif intent.kind == "exit_vehicle":
            self._handle_exit_vehicle(entity_id)
        elif intent.kind == "switch_seat":
            self._handle_switch_seat(entity_id)
        elif intent.kind == "chat":
            await self._handle_chat(entity_id, intent)
        elif intent.kind == "squad":
            await self._handle_squad(entity_id, intent)
        elif intent.kind == "loadout":
            await self._handle_loadout(entity_id, intent)
        elif intent.kind == "inventory":
            await self._handle_inventory_readout(entity_id)
        elif intent.kind == "skill":
            await self._handle_skill(entity_id, intent)
        elif intent.kind == "attachment":
            await self._handle_attachment(entity_id, intent)
        elif intent.kind == "staff":
            await self._handle_staff(entity_id, intent)
        elif intent.kind == "data_edit":
            await self._handle_data_edit(entity_id, intent)
        elif intent.kind == "ops":
            await self._handle_ops(entity_id, intent)
        elif intent.kind == "online_players":
            await self._handle_online_players(entity_id)
        elif intent.kind == "server_uptime":
            await self._handle_server_uptime(entity_id)
        elif intent.kind == "ping":
            await self._handle_ping(entity_id, intent)
        elif intent.kind == "stats":
            await self._handle_stats(entity_id)
        elif intent.kind == "leaderboard":
            await self._handle_leaderboard(entity_id)

    async def _handle_data_edit(self, entity_id: int, intent: Intent) -> None:
        """The wire side of the wx data editor (6.5/6.6, README §8b) --
        ZHA's editor was a menu tree over its network protocol and this
        keeps that shape: the server owns content/ and writes to it,
        gated by the content_publish permission (owner in the shipped
        catalog). Publishes are audited (5.3) before they take effect,
        and validation is the server's own boot-time gate, so an
        editor-published file can't be one the server would refuse on
        the next restart."""
        actor = self.world.entities.get(entity_id)
        if actor is None or not self._has_permission(entity_id, "content_publish"):
            await self._send_announce(
                entity_id,
                Announce(kind="data_edit_result", data={"ok": False, "errors": ["You don't have that power."]}),
            )
            return
        action = str(intent.data.get("action", ""))
        if action == "get_weapon":
            weapon_id = str(intent.data.get("weapon_id", ""))
            config = self.content.weapons.get(weapon_id)
            if config is None:
                await self._send_announce(
                    entity_id,
                    Announce(kind="data_edit_result", data={"ok": False, "errors": ["No such weapon."]}),
                )
                return
            doc = dataclasses.asdict(config)
            # Not authored fields: weapon_id is the filename, silenced is
            # stamped at runtime by the Suppressor attachment (4.5).
            doc.pop("weapon_id", None)
            doc.pop("silenced", None)
            await self._send_announce(
                entity_id,
                Announce(kind="data_edit_result", data={"ok": True, "weapon_id": weapon_id, "doc": doc}),
            )
            return
        if action == "get_vehicle":
            vehicle_id = str(intent.data.get("vehicle_id", ""))
            config = self.content.vehicles.get(vehicle_id)
            if config is None:
                await self._send_announce(
                    entity_id,
                    Announce(kind="data_edit_result", data={"ok": False, "errors": ["No such vehicle."]}),
                )
                return
            doc = dataclasses.asdict(config)
            doc.pop("vehicle_id", None)  # derived from the filename
            await self._send_announce(
                entity_id,
                Announce(kind="data_edit_result", data={"ok": True, "vehicle_id": vehicle_id, "doc": doc}),
            )
            return
        if action == "publish_vehicle":
            await self._publish_vehicle(entity_id, intent)
            return
        if action == "publish_weapon":
            weapon_id = str(intent.data.get("weapon_id", "")).strip()
            doc = intent.data.get("doc")
            if not weapon_id or not re.fullmatch(r"[a-z0-9_]+", weapon_id):
                await self._send_announce(
                    entity_id,
                    Announce(
                        kind="data_edit_result",
                        data={"ok": False, "errors": ["Weapon id must be lowercase letters, digits, underscores."]},
                    ),
                )
                return
            if not isinstance(doc, dict):
                await self._send_announce(
                    entity_id,
                    Announce(kind="data_edit_result", data={"ok": False, "errors": ["Missing weapon document."]}),
                )
                return
            errors = validate_weapon_data(doc, weapon_id)
            if errors:
                await self._send_announce(
                    entity_id,
                    Announce(kind="data_edit_result", data={"ok": False, "errors": errors[:6]}),
                )
                return
            if not await self._audit(actor, f"publish weapon {weapon_id}", self._reason_of(intent) or "-", None):
                await self._send_announce(
                    entity_id,
                    Announce(kind="data_edit_result", data={"ok": False, "errors": ["Staff system unavailable; not published."]}),
                )
                return
            target = self.content.content_dir / "weapons" / f"{weapon_id}.json"
            tmp = target.with_suffix(".json.new")
            tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            tmp.replace(target)
            reloaded = False
            if intent.data.get("reload"):
                try:
                    fresh = ContentRegistry.load(self.content.content_dir)
                except ContentError as exc:
                    # The written file is valid per-weapon but the whole
                    # registry load can still fail (e.g. a duplicate
                    # elsewhere); roll the file back rather than leave a
                    # server that can't boot.
                    target.unlink(missing_ok=True)
                    await self._send_announce(
                        entity_id,
                        Announce(
                            kind="data_edit_result",
                            data={"ok": False, "errors": [f"Registry reload failed, publish rolled back: {exc}"]},
                        ),
                    )
                    return
                self.content = fresh
                if self.content.weapons.get(self.default_weapon.weapon_id) is not None:
                    self.default_weapon = self.content.weapons[self.default_weapon.weapon_id]
                reloaded = True
            await self._send_announce(
                entity_id,
                Announce(
                    kind="data_edit_result",
                    data={"ok": True, "weapon_id": weapon_id, "saved": str(target), "reloaded": reloaded},
                ),
            )
            return
        await self._send_announce(
            entity_id,
            Announce(kind="data_edit_result", data={"ok": False, "errors": [f"Unknown data edit action '{action}'."]}),
        )

    async def _publish_vehicle(self, entity_id: int, intent: Intent) -> None:
        """6.6: same gates as the weapon publish, plus the roster
        cross-check that keeps mounted-weapon assignment honest."""
        vehicle_id = str(intent.data.get("vehicle_id", "")).strip()
        doc = intent.data.get("doc")
        if not vehicle_id or not re.fullmatch(r"[a-z0-9_]+", vehicle_id):
            await self._send_announce(
                entity_id,
                Announce(
                    kind="data_edit_result",
                    data={"ok": False, "errors": ["Vehicle id must be lowercase letters, digits, underscores."]},
                ),
            )
            return
        if not isinstance(doc, dict):
            await self._send_announce(
                entity_id,
                Announce(kind="data_edit_result", data={"ok": False, "errors": ["Missing vehicle document."]}),
            )
            return
        errors = validate_vehicle_data(doc, vehicle_id, known_weapons=set(self.content.weapons))
        if errors:
            await self._send_announce(
                entity_id,
                Announce(kind="data_edit_result", data={"ok": False, "errors": errors[:6]}),
            )
            return
        actor = self.world.entities.get(entity_id)
        if not await self._audit(actor, f"publish vehicle {vehicle_id}", self._reason_of(intent) or "-", None):
            await self._send_announce(
                entity_id,
                Announce(kind="data_edit_result", data={"ok": False, "errors": ["Staff system unavailable; not published."]}),
            )
            return
        target = self.content.content_dir / "vehicles" / f"{vehicle_id}.json"
        tmp = target.with_suffix(".json.new")
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(target)
        reloaded = False
        if intent.data.get("reload"):
            try:
                fresh = ContentRegistry.load(self.content.content_dir)
            except ContentError as exc:
                target.unlink(missing_ok=True)
                await self._send_announce(
                    entity_id,
                    Announce(
                        kind="data_edit_result",
                        data={"ok": False, "errors": [f"Registry reload failed, publish rolled back: {exc}"]},
                    ),
                )
                return
            self.content = fresh
            reloaded = True
        await self._send_announce(
            entity_id,
            Announce(
                kind="data_edit_result",
                data={"ok": True, "vehicle_id": vehicle_id, "saved": str(target), "reloaded": reloaded},
            ),
        )

    async def _handle_ops(self, entity_id: int, intent: Intent) -> None:
        """The ops dashboard's data plane (6.7): live metrics, the player
        list, and broadcast -- polled over each viewer's own staff
        connection, the way the donor's Flask panel polled its server
        state, but through the game protocol so no second port or web
        stack exists to secure."""
        action = str(intent.data.get("action", ""))
        if action in ("metrics", "players") and not self._has_permission(
            entity_id, "reports_view"
        ):
            await self._send_announce(
                entity_id, Announce(kind="ops_result", data={"ok": False, "errors": ["You don't have that power."]})
            )
            return
        if action == "metrics":
            entities = list(self.world.entities.values())
            await self._send_announce(
                entity_id,
                Announce(
                    kind="ops_result",
                    data={
                        "ok": True,
                        "action": "metrics",
                        "metrics": {
                            "uptime_s": round(time.monotonic() - self.started_at, 1),
                            "players_online": len(
                                [e for e in entities if e.player_id]
                            ),
                            "entities": len(entities),
                            "vehicles": len(self.vehicles.vehicles),
                            "frozen": len(self.frozen),
                            "muted": len(self.muted_until),
                            "spectating": len(self.spectating),
                        },
                    },
                ),
            )
            return
        if action == "players":
            rows = []
            for other in self.world.entities.values():
                if not other.player_id:
                    continue
                profile = self.staff.get(other.entity_id)
                rows.append(
                    {
                        "username": other.username,
                        "entity_id": other.entity_id,
                        "hp": other.hp,
                        "role": profile.role_name if profile else "Player",
                        "level": profile.level if profile else 0,
                        "frozen": other.entity_id in self.frozen,
                    }
                )
            await self._send_announce(
                entity_id,
                Announce(kind="ops_result", data={"ok": True, "action": "players", "players": rows}),
            )
            return
        if action == "announce":
            if not self._has_permission(entity_id, "broadcast"):
                await self._send_announce(
                    entity_id,
                    Announce(kind="ops_result", data={"ok": False, "errors": ["You don't have that power."]}),
                )
                return
            text = str(intent.data.get("text", "")).strip()[:300]
            if not text:
                await self._send_announce(
                    entity_id,
                    Announce(kind="ops_result", data={"ok": False, "errors": ["A broadcast needs text."]}),
                )
                return
            actor = self.world.entities.get(entity_id)
            if not await self._audit(actor, "broadcast", text, None):
                await self._send_announce(
                    entity_id,
                    Announce(kind="ops_result", data={"ok": False, "errors": ["Staff system unavailable; not sent."]}),
                )
                return
            await self._announce_all(f"Server announcement: {text}")
            await self._send_announce(entity_id, Announce(kind="ops_result", data={"ok": True, "action": "announce"}))
            return
        await self._send_announce(
            entity_id,
            Announce(kind="ops_result", data={"ok": False, "errors": [f"Unknown ops action '{action}'."]}),
        )

    async def _handle_fire(self, entity_id: int, thrown: bool = False) -> None:
        shooter = self.world.entities.get(entity_id)
        if shooter is not None and shooter.vehicle_id is not None:
            # A seated gunner fires the vehicle's mounted weapon instead
            # of their own -- vehicles carry no alt-throw mode in Tier 1,
            # so a "throw" intent from a seat just does nothing.
            if not thrown:
                self._handle_vehicle_fire(shooter)
            return
        weapon_state = self.weapon_states.get(entity_id)
        if shooter is None or weapon_state is None or shooter.state is not EntityState.ALIVE:
            return
        now = time.monotonic()
        if not weapon_state.can_fire(now):
            # An empty weapon has to *sound* empty. Silence here is
            # indistinguishable from a weapon that just isn't firing,
            # which leaves a player with no way to know they need to
            # reload. Cooldown stays silent -- that one self-corrects.
            weapon_state.update(now)
            if not weapon_state.infinite_ammo and weapon_state.ammo <= 0:
                self._pending_events.append(
                    {
                        "type": "weapon_empty",
                        "entity_id": entity_id,
                        "weapon_id": weapon_state.config.weapon_id,
                    }
                )
            return
        config = weapon_state.config
        if config.category in CONSUMABLE_CATEGORIES:
            inventory = self.inventories.setdefault(entity_id, Inventory())
            if not inventory.take(config.weapon_id):
                # Same rule as weapon_empty: running out must *sound*
                # like running out. Silence reads as a broken key.
                self._pending_events.append(
                    {
                        "type": "weapon_empty",
                        "entity_id": entity_id,
                        "weapon_id": config.weapon_id,
                    }
                )
                await self._send_announce(
                    entity_id,
                    Announce(
                        kind="inventory",
                        text=f"No {config.display_name or config.weapon_id} left.",
                    ),
                )
                return
        weapon_state.consume_shot(now)
        self._pending_events.append(
            {
                "type": "shot_fired",
                "entity_id": entity_id,
                "weapon_id": config.weapon_id,
                "thrown": thrown,
                "silenced": config.silenced,
            }
        )

        # Behavior class decides what firing actually does (Phase 2.2).
        # config.guided always spawns a projectile, regardless of
        # behavior -- a hitscan/melee weapon with guided:true fires a
        # homing shot instead of resolving instantly, no other config
        # change required (README §7's "parameterize, don't multiply
        # classes": guided isn't its own behavior class, it's a flag any
        # weapon can carry).
        behavior = behavior_for(config)
        if thrown or config.guided or behavior in (WeaponBehavior.PROJECTILE, WeaponBehavior.EXPLOSIVE):
            projectile = self.projectiles.spawn(shooter, config, thrown=thrown)
            self._pending_events.append(
                {
                    "type": "projectile_spawned",
                    "entity_id": entity_id,
                    "projectile_id": projectile.projectile_id,
                    "weapon_id": config.weapon_id,
                    "x": projectile.x,
                    "y": projectile.y,
                    "z": projectile.z,
                }
            )
            return

        if behavior is WeaponBehavior.DEPLOYABLE:
            deployable = self.deployables.place(shooter, config, now)
            self._pending_events.append(
                {
                    "type": "deployable_placed",
                    "entity_id": entity_id,
                    "deployable_id": deployable.deployable_id,
                    "weapon_id": config.weapon_id,
                    "x": deployable.x,
                    "y": deployable.y,
                    "z": deployable.z,
                }
            )
            return

        # HITSCAN and MELEE both resolve instantly; only their range,
        # spread and sound differ, and those are config -- plus any aim
        # skill (Phase 4.4), which tightens the cone by replacing the
        # config for this one resolve.
        spread_mult = self._skill_multiplier(entity_id, "spread")
        if spread_mult != 1.0:
            config = dataclasses.replace(config, spread=config.spread * spread_mult)
        target, damage = resolve_hitscan(
            shooter,
            list(self.world.entities.values()),
            config,
            self.world.map_data,
            cover=self.deployables.cover(),
        )
        if target is None:
            return
        self._apply_hit(target, damage, attacker_id=entity_id)

    def _handle_vehicle_fire(self, shooter: Entity) -> None:
        """Fire a vehicle's mounted weapon from a gunner seat (Phase 2.4).
        Targeting resolves from the gun's own facing (vehicle.aim_point --
        the turret's, if turreted, independent of the hull; otherwise the
        hull's, so a fixed gun can only hit what the driver is already
        facing), but the hit/kill is attributed to the player for stats
        and kill-feed -- a vehicle doesn't have a k/d ratio."""
        vehicle = self.vehicles.vehicles.get(shooter.vehicle_id)
        if vehicle is None or vehicle.destroyed or vehicle.weapon_state is None:
            return
        if shooter.seat != vehicle.config.weapon_seat:
            return
        now = time.monotonic()
        if not vehicle.weapon_state.can_fire(now):
            return
        config = vehicle.weapon_state.config
        vehicle.weapon_state.consume_shot(now)
        self._pending_events.append(
            {
                "type": "shot_fired",
                "entity_id": shooter.entity_id,
                "weapon_id": config.weapon_id,
                "thrown": False,
            }
        )
        # Occupants are physically at the vehicle's own position (synced
        # every tick) -- resolve_hitscan's shooter-identity check can't
        # exclude them the way it excludes a player from their own shot,
        # since the "shooter" here is the Vehicle, not an Entity in this
        # list at all. Without this, a gunner's own crew would be the
        # nearest "target" at distance zero, every time.
        crew_ids = set(vehicle.occupants.values())
        targets = [e for e in self.world.entities.values() if e.entity_id not in crew_ids]
        target, damage = resolve_hitscan(
            vehicle.aim_point,
            targets,
            config,
            self.world.map_data,
            cover=self.deployables.cover(),
        )
        if target is None:
            return
        self._apply_hit(target, damage, attacker_id=shooter.entity_id)

    def _handle_reload(self, entity_id: int) -> None:
        """Start a reload if the weapon can take one.

        Without this every magazine-fed weapon ran dry permanently -- the
        keybind existed and sent nothing. The 'empty' cue matters as much
        as the reload itself: dry-firing is otherwise indistinguishable
        from a weapon that simply isn't shooting.
        """
        shooter = self.world.entities.get(entity_id)
        weapon_state = self.weapon_states.get(entity_id)
        if shooter is None or weapon_state is None or shooter.state is not EntityState.ALIVE:
            return
        reload_mult = self._skill_multiplier(entity_id, "reload")
        if not weapon_state.start_reload(speed_multiplier=reload_mult):
            return
        self._pending_events.append(
            {
                "type": "reload_started",
                "entity_id": entity_id,
                "weapon_id": weapon_state.config.weapon_id,
                "duration_ms": (weapon_state.config.reload_time or 0) * reload_mult,
                # Positioned so other players hear *where* someone is
                # reloading -- it says both where they are and that
                # they're briefly harmless.
                "x": shooter.x,
                "y": shooter.y,
                "z": shooter.z,
            }
        )

    def _process_reloads(self) -> None:
        """Finish reloads whose timer has run out, announcing each once.

        The completion cue is what tells a player they can shoot again --
        counting seconds in your head is not a reasonable substitute.
        """
        now = time.monotonic()
        for entity_id, weapon_state in self.weapon_states.items():
            if not weapon_state.reloading:
                continue
            weapon_state.update(now)
            if weapon_state.reloading:
                continue
            self._pending_events.append(
                {
                    "type": "reload_finished",
                    "entity_id": entity_id,
                    "weapon_id": weapon_state.config.weapon_id,
                    "ammo": weapon_state.ammo,
                }
            )

    async def _handle_interact(self, entity_id: int) -> None:
        """Use whatever is in reach. Currently only resupply crates.

        Always answers, even with nothing nearby: pressing use and
        hearing silence gives a player no way to tell "there's nothing
        here" from "the key isn't working".
        """
        entity = self.world.entities.get(entity_id)
        weapon_state = self.weapon_states.get(entity_id)
        if entity is None or weapon_state is None or entity.state is not EntityState.ALIVE:
            return

        crate = self.deployables.resupply_near(entity)
        if crate is None and self.lootsim is not None:
            pile = self._loot_in_reach(entity)
            if pile is not None:
                await self._handle_loot_pickup(entity_id, pile)
                return
        if crate is None:
            await self._send_announce(
                entity_id, Announce(kind="interact", text="Nothing here to use.")
            )
            return
        if weapon_state.infinite_ammo:
            await self._send_announce(
                entity_id,
                Announce(kind="interact", text="This weapon does not use ammunition."),
            )
            return

        weapon_state.refill()
        crate.uses_remaining -= 1
        if crate.uses_remaining <= 0:
            self.deployables.consume(crate.deployable_id)
        self._pending_events.append(
            {
                "type": "resupplied",
                "entity_id": entity_id,
                "weapon_id": weapon_state.config.weapon_id,
                "x": crate.x,
                "y": crate.y,
                "z": crate.z,
                "depleted": crate.uses_remaining <= 0,
            }
        )
        await self._send_announce(
            entity_id,
            Announce(kind="interact", text=f"Resupplied, {weapon_state.ammo} rounds."),
        )

    LOOT_PICKUP_RANGE = 3.0
    """World units. Interact reach for a loot pile -- same feel as the
    vehicle enter range: "walk up to it" has to be unambiguous."""

    def _loot_in_reach(self, entity: Entity) -> LootPile | None:
        nearest: LootPile | None = None
        best = self.LOOT_PICKUP_RANGE
        if self.lootsim is None:
            return None
        for pile in self.lootsim.piles.values():
            distance = get_2d_distance(entity.x, entity.y, pile.x, pile.y)
            if distance <= best:
                nearest, best = pile, distance
        return nearest

    async def _handle_loot_pickup(self, entity_id: int, pile: LootPile) -> None:
        taken = self.lootsim.pickup(pile.loot_id)
        if taken is None:
            return  # someone else grabbed it first; their announce tells the story
        inventory = self.inventories.setdefault(entity_id, Inventory())
        inventory.give(taken.item, taken.amount)
        config = self.content.weapons.get(taken.item)
        label = config.display_name or taken.item if config else taken.item
        await self._send_announce(
            entity_id,
            Announce(
                kind="inventory",
                text=f"Picked up {taken.amount}x {label}.",
            ),
        )

    async def _handle_loadout(self, entity_id: int, intent: Intent) -> None:
        """Apply a named loadout preset (Phase 4.2).

        §6 decision: loadouts are convenience, not a store -- every
        preset is available to everyone, so this is a quick-switch, and
        the response tells the player exactly what they now carry."""
        preset_id = str(intent.data.get("name", ""))
        loadout = self.content.loadouts.get(preset_id)
        if loadout is None:
            known = ", ".join(sorted(self.content.loadouts)) or "none installed"
            await self._send_announce(
                entity_id,
                Announce(
                    kind="loadout",
                    text=f"Unknown loadout '{preset_id}'. Available: {known}.",
                ),
            )
            return
        self.loadout_of[entity_id] = preset_id
        entity = self.world.entities.get(entity_id)
        if entity is not None and entity.state is EntityState.ALIVE:
            self._equip_spawn_kit(entity_id)
        await self._send_announce(
            entity_id,
            Announce(
                kind="loadout",
                text=(
                    f"Loadout {loadout.display_name} applied. "
                    f"{self._weapon_display_name(loadout.weapons[0])} equipped."
                ),
            ),
        )

    async def _handle_inventory_readout(self, entity_id: int) -> None:
        """Speak what the player carries (the ZHA cycle_inv hotkey's
        job, minus the cycling -- counted items are few enough to list)."""
        inventory = self.inventories.get(entity_id)
        counts = inventory.snapshot() if inventory else {}
        if not counts:
            await self._send_announce(
                entity_id,
                Announce(kind="inventory", text="No throwables or deployables left."),
            )
            return
        parts = []
        for item in sorted(counts, key=lambda i: self._weapon_display_name(i).lower()):
            parts.append(f"{self._weapon_display_name(item)} x{counts[item]}")
        await self._send_announce(
            entity_id,
            Announce(kind="inventory", text="Carrying: " + ", ".join(parts) + "."),
        )

    def _weapon_display_name(self, weapon_id: str) -> str:
        config = self.content.weapons.get(weapon_id)
        if config is not None and config.display_name:
            return config.display_name
        return weapon_id

    # -- skills (Phase 4.4) --------------------------------------------

    def _skills_config(self) -> SkillsConfig | None:
        return self.content.skills

    async def _seed_session_skills(self, entity_id: int, player_id: uuid.UUID) -> None:
        """Load purchased levels into the per-connection cache. A DB
        hiccup must not block spawning -- the tree just reads unspent
        until the next login (purchases are refused without the DB, so
        nothing can drift in between)."""
        levels: dict[str, int] = {}
        try:
            async with async_session() as session:
                levels = await PlayerSkillRepo(session).levels_for(player_id)
        except Exception:
            log.exception("could not load skills for entity %d", entity_id)
        self.skill_sets[entity_id] = SkillSet(levels=levels)

    def _skill_set(self, entity_id: int) -> SkillSet:
        return self.skill_sets.setdefault(entity_id, SkillSet())

    def _skill_points(self, entity_id: int) -> int:
        config = self._skills_config()
        if config is None:
            return 0
        return points_available(
            self.player_xp.get(entity_id, 0), config, self._skill_set(entity_id)
        )

    def _skill_rank_index(self, entity_id: int) -> int:
        if self.rank_ladder is None:
            return 0
        return self.rank_ladder.rank_index_for(self.player_xp.get(entity_id, 0))

    async def _handle_skill(self, entity_id: int, intent: Intent) -> None:
        config = self._skills_config()
        if config is None:
            await self._send_announce(
                entity_id,
                Announce(kind="skill_error", text="This server has no skill tree."),
            )
            return
        action = str(intent.data.get("action", "list"))
        if action == "list":
            await self._announce_skill_state(entity_id)
            return
        skill_id = str(intent.data.get("name", ""))
        skill = config.skills.get(skill_id)
        if skill is None:
            await self._send_announce(
                entity_id,
                Announce(kind="skill_error", text=f"Unknown skill '{skill_id}'."),
            )
            return
        if action == "buy":
            await self._handle_skill_buy(entity_id, config, skill)
        elif action == "use":
            await self._handle_skill_use(entity_id, config, skill)

    async def _handle_skill_buy(self, entity_id: int, config: SkillsConfig, skill) -> None:
        assert self.rank_ladder is not None  # validated: unlock ranks exist
        set_ = self._skill_set(entity_id)
        current = set_.level(skill.id)
        if current >= skill.max_level:
            await self._send_announce(
                entity_id,
                Announce(kind="skill_error", text=f"{skill.display_name} is fully mastered."),
            )
            return
        unlock_index = self.rank_ladder.index_of_rank(skill.unlock_rank)
        if self._skill_rank_index(entity_id) < (unlock_index or 0):
            await self._send_announce(
                entity_id,
                Announce(
                    kind="skill_error",
                    text=f"{skill.display_name} unlocks at rank {skill.unlock_rank}.",
                ),
            )
            return
        next_cost = skill.costs[current]
        points = self._skill_points(entity_id)
        if points < next_cost:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="skill_error",
                    text=(
                        f"Not enough skill points for {skill.display_name}: "
                        f"need {next_cost}, have {points}."
                    ),
                ),
            )
            return
        entity = self.world.entities.get(entity_id)
        if entity is None or entity.player_id is None:
            return
        if not await self._persist_skill_level(entity.player_id, skill.id, current + 1):
            await self._send_announce(
                entity_id,
                Announce(kind="skill_error", text="Skills are unavailable right now."),
            )
            return
        set_.levels[skill.id] = current + 1
        await self._send_announce(
            entity_id,
            Announce(
                kind="skill",
                text=(
                    f"{skill.display_name} is now level {current + 1} of {skill.max_level}. "
                    f"{self._skill_points(entity_id)} skill points left."
                ),
            ),
        )

    async def _persist_skill_level(self, player_id: str, skill_id: str, level: int) -> bool:
        """The one durable write in the skill system. False = the DB is
        unreachable, and the purchase is refused rather than cached-only
        -- a restart would silently eat the points otherwise."""
        try:
            async with async_session() as session:
                await PlayerSkillRepo(session).set_level(uuid.UUID(player_id), skill_id, level)
            return True
        except Exception:
            log.exception("could not persist skill purchase for %s", player_id)
            return False

    async def _handle_skill_use(self, entity_id: int, config: SkillsConfig, skill) -> None:
        set_ = self._skill_set(entity_id)
        if not skill.active:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="skill_error",
                    text=f"{skill.display_name} is passive -- it's always on.",
                ),
            )
            return
        if set_.level(skill.id) < 1:
            await self._send_announce(
                entity_id,
                Announce(kind="skill_error", text=f"You don't own {skill.display_name}."),
            )
            return
        activated, cooldown_left = activate(set_, skill)
        if not activated:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="skill_error",
                    text=(
                        f"{skill.display_name} is cooling down: "
                        f"{cooldown_left:.0f} seconds left."
                    ),
                ),
            )
            return
        await self._send_announce(
            entity_id, Announce(kind="skill", text=f"{skill.display_name} active.")
        )

    async def _announce_skill_state(self, entity_id: int) -> None:
        """The menu snapshot: everything the client needs to browse, buy
        and activate without another round trip per arrow key."""
        config = self._skills_config()
        if config is None:
            return
        set_ = self._skill_set(entity_id)
        now = time.monotonic()
        entries = []
        for skill_id, skill in sorted(
            config.skills.items(), key=lambda kv: kv[1].display_name.lower()
        ):
            unlocked = self._skill_rank_index(entity_id) >= (
                self.rank_ladder.index_of_rank(skill.unlock_rank) or 0
            )
            entries.append(
                {
                    "id": skill_id,
                    "name": skill.display_name,
                    "level": set_.level(skill_id),
                    "max_level": skill.max_level,
                    "next_cost": set_.cost_of_next(skill),
                    "unlock_rank": skill.unlock_rank,
                    "unlocked": unlocked,
                    "active": skill.active,
                    "owned": set_.level(skill_id) >= 1,
                    "cooldown_left_ms": max(
                        0.0, (set_.cooldown_until.get(skill_id, 0.0) - now) * 1000
                    ),
                    "description": effect_description(skill),
                }
            )
        await self._send_announce(
            entity_id,
            Announce(
                kind="skills",
                text=f"{self._skill_points(entity_id)} skill points available.",
                data={"points": self._skill_points(entity_id), "skills": entries},
            ),
        )

    def _skill_multiplier(self, entity_id: int, effect: str) -> float:
        config = self._skills_config()
        if config is None or entity_id not in self.skill_sets:
            return 1.0
        return passive_multiplier(self.skill_sets[entity_id], config, effect)

    def _skill_bonus(self, entity_id: int, effect: str) -> float:
        config = self._skills_config()
        if config is None or entity_id not in self.skill_sets:
            return 0.0
        return additive_bonus(self.skill_sets[entity_id], config, effect)

    # -- weapon attachments (Phase 4.5) ---------------------------------

    async def _seed_session_attachments(self, entity_id: int, player_id: uuid.UUID) -> None:
        """Rebuild the per-connection attachment cache from the inventory
        table. A DB hiccup must not block spawning -- the player just
        logs their attachments in plain until reconnect."""
        owned: dict[str, set[str]] = {}
        try:
            async with async_session() as session:
                keys = await InventoryRepo(session).keys_for(player_id)
            for key in keys:
                attachment_id, sep, weapon_id = key.partition(ATTACHMENT_KEY_SEPARATOR)
                if sep and attachment_id and weapon_id:
                    owned.setdefault(weapon_id, set()).add(attachment_id)
        except Exception:
            log.exception("could not load attachments for entity %d", entity_id)
        self.attachments_of[entity_id] = owned

    def _attachment_spend(self, entity_id: int) -> int:
        """Points tied up in owned attachments -- same budget as skills,
        so the two systems can't double-spend the same surplus."""
        config_attachments = self.content.attachments
        if not config_attachments:
            return 0
        total = 0
        for weapon_ids in self.attachments_of.get(entity_id, {}).values():
            for attachment_id in weapon_ids:
                attachment = config_attachments.get(attachment_id)
                if attachment is not None:
                    total += attachment.cost
        return total

    def _skill_points(self, entity_id: int) -> int:
        config = self._skills_config()
        if config is None:
            return 0
        return points_available(
            self.player_xp.get(entity_id, 0),
            config,
            self._skill_set(entity_id),
            extra_spent=self._attachment_spend(entity_id),
        )

    def _owned_attachments(self, entity_id: int, weapon_id: str) -> list[AttachmentDef]:
        ids = self.attachments_of.get(entity_id, {}).get(weapon_id, ())
        return [
            self.content.attachments[a]
            for a in ids
            if a in self.content.attachments
        ]

    def _effective_config(self, entity_id: int, base: WeaponConfig) -> WeaponConfig:
        """The weapon's config with this player's attachments applied.
        The only place attachment effects touch the sim -- every equip
        path builds its WeaponState through here, so state and cache
        can't disagree."""
        import math as _math

        config = base
        for attachment in self._owned_attachments(entity_id, base.weapon_id):
            effects = attachment.effects
            if effects.get("silenced"):
                config = dataclasses.replace(config, silenced=True)
            mag_mult = effects.get("mag_multiplier")
            if isinstance(mag_mult, (int, float)) and config.mag_size is not None:
                config = dataclasses.replace(
                    config, mag_size=_math.ceil(config.mag_size * mag_mult)
                )
            range_bonus = effects.get("range_bonus")
            if isinstance(range_bonus, (int, float)):
                config = dataclasses.replace(config, range=config.range + range_bonus)
            spread_mult = effects.get("spread_multiplier")
            if isinstance(spread_mult, (int, float)):
                config = dataclasses.replace(
                    config, spread=config.spread * spread_mult
                )
            reload_mult = effects.get("reload_multiplier")
            if isinstance(reload_mult, (int, float)) and config.reload_time is not None:
                config = dataclasses.replace(
                    config, reload_time=config.reload_time * reload_mult
                )
        return config

    def _weapon_state_for(self, entity_id: int, weapon_id: str) -> WeaponState | None:
        base = self.content.weapons.get(weapon_id)
        if base is None:
            return None
        return WeaponState(config=self._effective_config(entity_id, base))

    async def _handle_attachment(self, entity_id: int, intent: Intent) -> None:
        if not self.content.attachments:
            await self._send_announce(
                entity_id,
                Announce(kind="attachment_error", text="This server has no attachments."),
            )
            return
        action = str(intent.data.get("action", "list"))
        if action == "list":
            await self._announce_attachment_state(entity_id)
            return
        attachment_id = str(intent.data.get("name", ""))
        attachment = self.content.attachments.get(attachment_id)
        if attachment is None:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="attachment_error", text=f"Unknown attachment '{attachment_id}'."
                ),
            )
            return
        entity = self.world.entities.get(entity_id)
        weapon_state = self.weapon_states.get(entity_id)
        if entity is None or weapon_state is None:
            return
        weapon_id = weapon_state.config.weapon_id
        if not attachment.fits(weapon_state.config):
            await self._send_announce(
                entity_id,
                Announce(
                    kind="attachment_error",
                    text=(
                        f"{attachment.display_name} doesn't fit the "
                        f"{self._weapon_display_name(weapon_id)}."
                    ),
                ),
            )
            return
        owned = self.attachments_of.setdefault(entity_id, {}).setdefault(weapon_id, set())
        if attachment_id in owned:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="attachment_error",
                    text=(
                        f"The {self._weapon_display_name(weapon_id)} already has a "
                        f"{attachment.display_name}."
                    ),
                ),
            )
            return
        points = self._skill_points(entity_id)
        if points < attachment.cost:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="attachment_error",
                    text=(
                        f"Not enough skill points for {attachment.display_name}: "
                        f"need {attachment.cost}, have {points}."
                    ),
                ),
            )
            return
        if entity.player_id is None:
            return
        if not await self._persist_attachment(entity.player_id, attachment_id, weapon_id):
            await self._send_announce(
                entity_id,
                Announce(
                    kind="attachment_error", text="Attachments are unavailable right now."
                ),
            )
            return
        owned.add(attachment_id)
        # Re-equip so the effect is live immediately -- a fresh
        # WeaponState, same rule as switch_weapon.
        new_state = self._weapon_state_for(entity_id, weapon_id)
        if new_state is not None:
            self.weapon_states[entity_id] = new_state
        await self._send_announce(
            entity_id,
            Announce(
                kind="attachment",
                text=(
                    f"{attachment.display_name} attached to the "
                    f"{self._weapon_display_name(weapon_id)}. "
                    f"{self._skill_points(entity_id)} skill points left."
                ),
            ),
        )

    async def _persist_attachment(
        self, player_id: str, attachment_id: str, weapon_id: str
    ) -> bool:
        try:
            async with async_session() as session:
                await InventoryRepo(session).add(
                    uuid.UUID(player_id),
                    f"{attachment_id}{ATTACHMENT_KEY_SEPARATOR}{weapon_id}",
                )
            return True
        except Exception:
            log.exception("could not persist attachment for %s", player_id)
            return False

    async def _announce_attachment_state(self, entity_id: int) -> None:
        weapon_state = self.weapon_states.get(entity_id)
        if weapon_state is None:
            return
        weapon_id = weapon_state.config.weapon_id
        owned = self.attachments_of.get(entity_id, {}).get(weapon_id, set())
        entries = []
        for att_id, attachment in sorted(
            self.content.attachments.items(), key=lambda kv: kv[1].display_name.lower()
        ):
            entries.append(
                {
                    "id": att_id,
                    "name": attachment.display_name,
                    "cost": attachment.cost,
                    "fits": attachment.fits(weapon_state.config),
                    "owned": att_id in owned,
                }
            )
        await self._send_announce(
            entity_id,
            Announce(
                kind="attachments",
                text=(
                    f"Attachments for the {self._weapon_display_name(weapon_id)}. "
                    f"{self._skill_points(entity_id)} skill points available."
                ),
                data={
                    "points": self._skill_points(entity_id),
                    "weapon_id": weapon_id,
                    "attachments": entries,
                },
            ),
        )

    # -- staff system (Phase 5) -------------------------------------------

    async def _seed_staff_profile(
        self, entity_id: int, player_id: uuid.UUID, username: str
    ) -> None:
        """Resolve the effective permission set once, at login. The env
        bootstrap (OWNER_USERNAMES) wins over the DB role -- it exists
        exactly to repair a DB whose roles are wrong. A DB hiccup yields
        a plain player profile: no powers rather than all powers."""
        profile = StaffProfile(player_id=str(player_id))
        roles = self.content.roles
        role = roles.roles.get("player")
        if username in OWNER_USERNAMES and "owner" in roles.roles:
            role = roles.roles["owner"]
            profile.role_id, profile.role_name, profile.level = (
                role.id,
                role.name,
                role.level,
            )
            profile.permissions = effective_permissions(role, set(), set())
            self.staff[entity_id] = profile
            return
        try:
            async with async_session() as session:
                repo = StaffRepo(session)
                role_id, level, role_permissions, grants, revocations = await repo.profile(
                    player_id
                )
            role = roles.roles.get(role_id)
            if role is not None:
                profile.role_id = role.id
                profile.role_name = role.name
                profile.level = role.level if not (grants or revocations) else level
                profile.permissions = effective_permissions(
                    role, grants, revocations
                ) if role.id == role_id else frozenset(role_permissions)
                # The role catalog is the level truth; a stale DB level
                # (file edited since seeding) is ignored.
                profile.level = role.level
                profile.permissions = effective_permissions(role, grants, revocations)
        except Exception:
            log.exception("could not load staff profile for entity %d", entity_id)
        self.staff[entity_id] = profile

    def _profile(self, entity_id: int) -> StaffProfile:
        return self.staff.get(entity_id) or StaffProfile(player_id="")

    def _has_permission(self, entity_id: int, permission: str) -> bool:
        return self._profile(entity_id).has(permission)

    async def _audit(
        self,
        actor: Entity,
        action: str,
        reason: str,
        target_entity_id: int | None = None,
    ) -> bool:
        """The mandatory-reason audit trail (§5.3). False = couldn't
        write, and every caller refuses the action -- an unauditable mod
        action doesn't happen."""
        target = (
            self.world.entities.get(target_entity_id) if target_entity_id is not None else None
        )
        target_player_id = uuid.UUID(target.player_id) if target and target.player_id else None
        try:
            async with async_session() as session:
                await StaffRepo(session).audit(
                    uuid.UUID(actor.player_id), action, reason, target_player_id
                )
            return True
        except Exception:
            log.exception("audit write failed for %s", action)
            return False

    def _resolve_target(self, entity_id: int, name: str) -> Entity | None:
        """Find a target by exact username (staff commands name players,
        never entity ids)."""
        for entity in self.world.entities.values():
            if entity.entity_id != entity_id and entity.username == name:
                return entity
        return None

    async def _handle_staff(self, entity_id: int, intent: Intent) -> None:
        action = str(intent.data.get("action", ""))
        handler = self._STAFF_ACTIONS.get(action)
        if handler is None:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text=f"Unknown staff action '{action}'."),
            )
            return
        await handler(self, entity_id, intent)

    async def _staff_require_target(
        self, entity_id: int, intent: Intent, permission: str
    ) -> Entity | None:
        """Shared gate: permission + named target + escalation rule.
        Returns the target or None (reason already spoken)."""
        if not self._has_permission(entity_id, permission):
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="You don't have that power.")
            )
            return None
        actor = self.world.entities.get(entity_id)
        if actor is None or not actor.player_id:
            return None
        target = self._resolve_target(entity_id, str(intent.data.get("target", "")))
        if target is None:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="No such player online."),
            )
            return None
        if not self._profile(entity_id).outranks(self._profile(target.entity_id)):
            await self._send_announce(
                entity_id,
                Announce(
                    kind="staff_error",
                    text="You can only act on players below your staff level.",
                ),
            )
            return None
        return target

    @staticmethod
    def _reason_of(intent: Intent) -> str:
        return str(intent.data.get("reason", "")).strip()

    async def _staff_kick(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "kick")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        reason = self._reason_of(intent) or "No reason given"
        if not await self._audit(actor, "kick", reason, target.entity_id):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        await self._send_announce(
            target.entity_id,
            Announce(kind="staff", text=f"You have been kicked. Reason: {reason}"),
        )
        # a kicked client's disconnect handles its own cleanup
        connection = self.clients.get(target.entity_id)
        if connection is not None:
            connection.close()

    async def _staff_warn(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "warn")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        reason = self._reason_of(intent)
        if not reason:
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="A warning needs a reason.")
            )
            return
        if not await self._audit(actor, "warn", reason, target.entity_id):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        await self._send_announce(
            target.entity_id,
            Announce(kind="staff", text=f"Warning from staff: {reason}"),
        )
        await self._send_announce(entity_id, Announce(kind="staff", text="Warning sent."))

    async def _staff_mute(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "mute")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        minutes = intent.data.get("minutes", 10)
        reason = self._reason_of(intent) or "No reason given"
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 1440:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Mute length must be 1-1440 minutes."),
            )
            return
        if not await self._audit(actor, f"mute {minutes}m", reason, target.entity_id):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        if target.player_id:
            try:
                async with async_session() as session:
                    await StaffRepo(session).add_ban_mute(
                        uuid.UUID(target.player_id),
                        "mute",
                        reason,
                        uuid.UUID(actor.player_id),
                        datetime.datetime.now(tz=datetime.UTC)
                        + datetime.timedelta(minutes=minutes),
                    )
            except Exception:
                log.exception("mute persist failed")
                await self._send_announce(
                    entity_id,
                    Announce(
                        kind="staff_error", text="Staff system unavailable; action refused."
                    ),
                )
                return
        self.muted_until[target.entity_id] = time.monotonic() + minutes * 60
        await self._send_announce(
            target.entity_id,
            Announce(kind="staff", text=f"You are muted for {minutes} minutes. {reason}"),
        )
        await self._send_announce(entity_id, Announce(kind="staff", text="Muted."))

    async def _staff_freeze(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "freeze")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        reason = self._reason_of(intent) or "No reason given"
        freeze = bool(intent.data.get("freeze", True))
        if not await self._audit(
            actor, "freeze" if freeze else "unfreeze", reason, target.entity_id
        ):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        if freeze:
            self.frozen.add(target.entity_id)
            await self._send_announce(
                target.entity_id,
                Announce(kind="staff", text=f"You have been frozen in place. {reason}"),
            )
            await self._send_announce(entity_id, Announce(kind="staff", text="Frozen."))
        else:
            self.frozen.discard(target.entity_id)
            await self._send_announce(
                target.entity_id, Announce(kind="staff", text="You have been unfrozen.")
            )
            await self._send_announce(entity_id, Announce(kind="staff", text="Unfrozen."))

    async def _staff_ban(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "ban")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        reason = self._reason_of(intent)
        if not reason:
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="A ban needs a reason.")
            )
            return
        hours = intent.data.get("hours")
        if hours is None:
            if not intent.data.get("confirm"):
                # §5.7: destructive + irreversible gets an explicit
                # second step, spoken.
                await self._send_announce(
                    entity_id,
                    Announce(
                        kind="staff_error",
                        text=(
                            f"Permanent ban of {target.username}: repeat the command "
                            "with confirm to proceed."
                        ),
                    ),
                )
                return
            days: float | None = None
        else:
            if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= 720:
                await self._send_announce(
                    entity_id,
                    Announce(kind="staff_error", text="Temp ban length must be 1-720 hours."),
                )
                return
            days = hours / 24.0
        if not await self._audit(
            actor, "permaban" if days is None else f"tempban {hours}h", reason, target.entity_id
        ):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        expires = (
            datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(days=days)
            if days is not None
            else None
        )
        try:
            async with async_session() as session:
                await StaffRepo(session).add_ban_mute(
                    uuid.UUID(target.player_id),
                    "ban",
                    reason,
                    uuid.UUID(actor.player_id),
                    expires,
                )
        except Exception:
            log.exception("ban persist failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        label = "permanently banned" if days is None else f"banned for {hours} hours"
        await self._send_announce(
            target.entity_id,
            Announce(
                kind="staff",
                text=(
                    f"You have been {label}. Reason: {reason}. "
                    "You can appeal from the login screen with /appeal."
                ),
            ),
        )
        connection = self.clients.get(target.entity_id)
        if connection is not None:
            connection.close()
        await self._send_announce(entity_id, Announce(kind="staff", text="Banned."))

    async def _staff_teleport(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "teleport")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        bring = bool(intent.data.get("bring", False))
        mover, destination = (
            (target, actor) if bring else (actor, target)
        )
        z = self.world.ground_height(destination.x, destination.y)
        mover.x, mover.y = destination.x, destination.y
        mover.z = mover.z if z is None else z
        label = "brought to you" if bring else f"teleported to {target.username}"
        if not await self._audit(actor, "bring" if bring else "goto", f"staff {label}", mover.entity_id):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        await self._send_announce(entity_id, Announce(kind="staff", text=f"{label.capitalize()}."))

    async def _staff_invisible(self, entity_id: int, intent: Intent) -> None:
        if not self._has_permission(entity_id, "invisible"):
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="You don't have that power.")
            )
            return
        on = not entity_id in self.invisible
        if on:
            self.invisible.add(entity_id)
            await self._send_announce(
                entity_id, Announce(kind="staff", text="Invisible mode on.")
            )
        else:
            self.invisible.discard(entity_id)
            await self._send_announce(
                entity_id, Announce(kind="staff", text="Invisible mode off.")
            )

    async def _staff_spectate(self, entity_id: int, intent: Intent) -> None:
        if intent.data.get("stop"):
            self.spectating.pop(entity_id, None)
            await self._send_announce(
                entity_id, Announce(kind="staff", text="Spectating stopped.")
            )
            return
        target = await self._staff_require_target(entity_id, intent, "spectate")
        if target is None:
            return
        self.spectating[entity_id] = target.entity_id
        await self._send_announce(
            entity_id,
            Announce(kind="staff", text=f"Spectating {target.username}. Escape to stop."),
        )

    async def _staff_report(self, entity_id: int, intent: Intent) -> None:
        """Any player may file a report (§5.6) -- no permission needed,
        but it needs a target and a reason, and rate-limits itself."""
        actor = self.world.entities.get(entity_id)
        target = self._resolve_target(entity_id, str(intent.data.get("target", "")))
        reason = self._reason_of(intent)
        if actor is None or target is None or not actor.player_id or not target.player_id:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Report needs an online target."),
            )
            return
        if not reason:
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="A report needs a reason.")
            )
            return
        last_report = self.chat_last_at.get(-entity_id, 0.0)
        now = time.monotonic()
        if now - last_report < 30.0:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Wait 30 seconds between reports."),
            )
            return
        self.chat_last_at[-entity_id] = now
        context = {
            "chat": [
                entry
                for entry in list(self._chat_log)[-20:]
                if entry[0] in (target.username, actor.username)
            ][-REPORT_CONTEXT_CHAT_LINES:],
            "target_kills": self.player_kills.get(target.entity_id, 0),
            "target_deaths": self.player_deaths.get(target.entity_id, 0),
        }
        try:
            async with async_session() as session:
                await StaffRepo(session).add_report(
                    uuid.UUID(actor.player_id),
                    uuid.UUID(target.player_id),
                    reason,
                    context,
                )
        except Exception:
            log.exception("report persist failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Reports are unavailable right now."),
            )
            return
        await self._send_announce(entity_id, Announce(kind="staff", text="Report filed."))

    async def _staff_reports(self, entity_id: int, intent: Intent) -> None:
        if not self._has_permission(entity_id, "reports_view"):
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="You don't have that power.")
            )
            return
        try:
            async with async_session() as session:
                reports = await StaffRepo(session).open_reports()
                names = {}
                for report in reports:
                    for pid in (report.reporter_player_id, report.target_player_id):
                        player = await session.get(Player, pid)
                        if player is not None:
                            names[pid] = player.username
        except Exception:
            log.exception("reports read failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Reports are unavailable right now."),
            )
            return
        if not reports:
            await self._send_announce(entity_id, Announce(kind="staff", text="No open reports."))
            return
        lines = [
            f"{names.get(r.reporter_player_id, '?')} reported "
            f"{names.get(r.target_player_id, '?')}: {r.reason}"
            for r in reports[:5]
        ]
        await self._send_announce(
            entity_id, Announce(kind="staff", text=f"{len(reports)} open. " + "; ".join(lines))
        )

    async def _staff_appeals(self, entity_id: int, intent: Intent) -> None:
        if not self._has_permission(entity_id, "appeals_review"):
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="You don't have that power.")
            )
            return
        try:
            async with async_session() as session:
                appeals = await StaffRepo(session).pending_appeals()
        except Exception:
            log.exception("appeals read failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Appeals are unavailable right now."),
            )
            return
        if not appeals:
            await self._send_announce(entity_id, Announce(kind="staff", text="No pending appeals."))
            return
        lines = [f"{a.username}: {a.text[:60]}" for a in appeals[:5]]
        await self._send_announce(
            entity_id, Announce(kind="staff", text=f"{len(appeals)} pending. " + "; ".join(lines))
        )

    async def _staff_appeal_decide(self, entity_id: int, intent: Intent) -> None:
        if not self._has_permission(entity_id, "appeals_review"):
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="You don't have that power.")
            )
            return
        actor = self.world.entities.get(entity_id)
        appeal_id = intent.data.get("id")
        approve = bool(intent.data.get("approve"))
        reason = self._reason_of(intent) or ("Appeal approved." if approve else "Appeal denied.")
        if not isinstance(appeal_id, str):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Appeal id required (see /appeals)."),
            )
            return
        try:
            async with async_session() as session:
                repo = StaffRepo(session)
                appeal = await repo.decide_appeal(
                    uuid.UUID(appeal_id), approve, uuid.UUID(actor.player_id), reason
                )
                if appeal is not None and approve:
                    pid = await repo.player_id_for_username(appeal.username)
                    if pid is not None:
                        await repo.lift_bans(pid)
        except Exception:
            log.exception("appeal decide failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Appeals are unavailable right now."),
            )
            return
        if appeal is None:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="No such pending appeal."),
            )
            return
        verdict = "approved" if approve else "denied"
        await self._send_announce(
            entity_id, Announce(kind="staff", text=f"Appeal {verdict}.")
        )

    async def _refresh_staff_profile(self, entity_id: int, player_id: uuid.UUID) -> None:
        """Re-resolve a connected player's StaffProfile from Postgres after
        a roles_manage change so it applies without a reconnect."""
        try:
            async with async_session() as session:
                role_id, level, _role_perms, grants, revocations = await StaffRepo(
                    session
                ).profile(player_id)
        except Exception:
            log.exception("staff profile refresh failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff", text="Your staff standing updates on next login."),
            )
            return
        role = self.content.roles.roles.get(role_id)
        if role is None:
            return
        self.staff[entity_id] = StaffProfile(
            player_id=str(player_id),
            role_id=role.id,
            role_name=role.name,
            level=level,
            permissions=effective_permissions(role, grants, revocations),
        )

    async def _staff_set_role(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "roles_manage")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        role_id = intent.data.get("role")
        role = self.content.roles.roles.get(role_id) if isinstance(role_id, str) else None
        if role is None:
            known = ", ".join(sorted(self.content.roles.roles))
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text=f"Unknown role. Roles: {known}."),
            )
            return
        if role.level >= self._profile(entity_id).level:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="staff_error",
                    text="You can only grant roles below your own staff level.",
                ),
            )
            return
        if not await self._audit(actor, f"setrole {role.id}", self._reason_of(intent) or "-", target.entity_id):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        try:
            async with async_session() as session:
                await StaffRepo(session).set_role(uuid.UUID(target.player_id), role.id)
        except Exception:
            log.exception("set_role failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        await self._refresh_staff_profile(target.entity_id, uuid.UUID(target.player_id))
        await self._send_announce(
            target.entity_id,
            Announce(kind="staff", text=f"Your staff role is now {role.name}."),
        )
        await self._send_announce(entity_id, Announce(kind="staff", text="Role set."))

    async def _staff_set_override(self, entity_id: int, intent: Intent) -> None:
        target = await self._staff_require_target(entity_id, intent, "roles_manage")
        if target is None:
            return
        actor = self.world.entities.get(entity_id)
        permission = intent.data.get("permission")
        if not isinstance(permission, str) or permission not in PERMISSIONS:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="staff_error",
                    text=f"Unknown permission. Flags: {', '.join(sorted(PERMISSIONS))}.",
                ),
            )
            return
        granted: bool | None = intent.data.get("granted")
        if granted is not None:
            granted = bool(granted)
        verb = "clears" if granted is None else ("grants" if granted else "revokes")
        if not await self._audit(
            actor, f"override {verb} {permission}", self._reason_of(intent) or "-", target.entity_id
        ):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        try:
            async with async_session() as session:
                await StaffRepo(session).set_override(
                    uuid.UUID(target.player_id), permission, granted
                )
        except Exception:
            log.exception("set_override failed")
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        await self._refresh_staff_profile(target.entity_id, uuid.UUID(target.player_id))
        await self._send_announce(entity_id, Announce(kind="staff", text="Override updated."))

    async def _announce_all(self, text: str) -> None:
        """A system message to every connected player -- restart notices,
        the one case where telling everyone at once IS the feature."""
        for connected in list(self.clients):
            await self._send_announce(connected, Announce(kind="staff", text=text))

    async def _staff_serverupdate(self, entity_id: int, intent: Intent) -> None:
        """Owner-triggered server update (6.3). The flow itself is
        fail-closed (a bad manifest keeps the current build serving);
        the only destructive part is the restart, so it wants an
        explicit confirm like a permaban."""
        if not self._has_permission(entity_id, "server_update"):
            await self._send_announce(
                entity_id, Announce(kind="staff_error", text="You don't have that power.")
            )
            return
        config = ServerUpdateConfig.from_env()
        if not config.base_url:
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="No update host is configured for this server."),
            )
            return
        if not intent.data.get("confirm"):
            await self._send_announce(
                entity_id,
                Announce(
                    kind="staff_error",
                    text="Repeat the command with confirm to update and restart the server.",
                ),
            )
            return
        actor = self.world.entities.get(entity_id)
        if not await self._audit(actor, "serverupdate", self._reason_of(intent) or "-", None):
            await self._send_announce(
                entity_id,
                Announce(kind="staff_error", text="Staff system unavailable; action refused."),
            )
            return
        await self._announce_all("The server is updating and will restart. Back in a moment.")
        # Blocking HTTP in a worker thread; the tick loop keeps ticking
        # right up until relaunch re-execs the process.
        applied = await asyncio.to_thread(
            run_server_update_flow,
            config,
            lambda text: log.info("server update: %s", text),
        )
        if not applied:
            await self._announce_all("The server update failed; the current build stays up.")
        # applied=True: run_server_update_flow already re-exec'd us.

    _STAFF_ACTIONS: ClassVar[dict[str, Callable]] = {
        "kick": _staff_kick,
        "warn": _staff_warn,
        "mute": _staff_mute,
        "freeze": _staff_freeze,
        "ban": _staff_ban,
        "teleport": _staff_teleport,
        "invisible": _staff_invisible,
        "spectate": _staff_spectate,
        "report": _staff_report,
        "reports": _staff_reports,
        "appeals": _staff_appeals,
        "decide_appeal": _staff_appeal_decide,
        "setrole": _staff_set_role,
        "setoverride": _staff_set_override,
        "serverupdate": _staff_serverupdate,
    }

    def _handle_switch_weapon(self, entity_id: int, intent: Intent) -> None:
        """Equip a different weapon from the content roster (Phase 2.3 --
        without this, adding weapons to content/weapons/ is content
        theater, since every player spawns hardcoded to one). A fresh
        WeaponState means a full mag and no cooldown carried over from
        whatever was equipped before.

        Silently ignores an unknown weapon_id rather than surfacing an
        error: the client only ever offers ids from the same registry it
        read off disk (server/content/loader.py), so a miss here means a
        stale client build, not a user mistake worth narrating."""
        weapon_id = intent.data.get("weapon_id")
        if not isinstance(weapon_id, str):
            return
        state = self._weapon_state_for(entity_id, weapon_id)
        if state is None:
            return
        # Built through _effective_config (Phase 4.5): re-equipping a
        # weapon re-applies this player's attachments to it.
        self.weapon_states[entity_id] = state

    def _handle_enter_vehicle(self, entity_id: int, intent: Intent) -> None:
        """Take the first empty seat of a nearby vehicle (Phase 2.4).
        Silently ignored (already seated/no such vehicle/too far/full) --
        the client already knows which vehicles are near from the
        StateDelta.vehicles it's been receiving, so a miss here means a
        stale client view (the vehicle moved/got destroyed/filled up
        between frames), not a mistake worth narrating."""
        entity = self.world.entities.get(entity_id)
        if entity is None or entity.vehicle_id is not None or entity.state is not EntityState.ALIVE:
            return
        vehicle = self.vehicles.vehicles.get(intent.data.get("vehicle_id"))
        if vehicle is None or vehicle.destroyed:
            return
        if get_2d_distance(entity.x, entity.y, vehicle.x, vehicle.y) > VEHICLE_ENTER_RANGE:
            return
        seat = vehicle.first_empty_seat()
        if seat is None:
            return
        vehicle.occupants[seat] = entity_id
        entity.vehicle_id = vehicle.vehicle_id
        entity.seat = seat
        is_gun_seat = vehicle.config.turreted and seat == vehicle.config.weapon_seat
        entity.x, entity.y, entity.z = vehicle.x, vehicle.y, vehicle.z
        entity.facing = vehicle.turret_facing if is_gun_seat else vehicle.facing
        self._pending_events.append(
            {
                "type": "entered_vehicle",
                "entity_id": entity_id,
                "vehicle_id": vehicle.vehicle_id,
                "vehicle_type": vehicle.config.vehicle_id,
                "seat": seat,
                "x": vehicle.x,
                "y": vehicle.y,
                "z": vehicle.z,
            }
        )

    def _handle_switch_seat(self, entity_id: int) -> None:
        """Dev convenience, not exposed by the compiled client once one
        exists (client/game/session.py's IS_DEV_BUILD gates the keybind
        that sends this) -- cycle to the next empty seat of the vehicle
        you're already in (e.g. driver -> gunner) without a full
        exit/re-enter. Silently ignored the same way enter/exit_vehicle
        are: not seated, or every other seat is already taken."""
        entity = self.world.entities.get(entity_id)
        if entity is None or entity.vehicle_id is None:
            return
        vehicle = self.vehicles.vehicles.get(entity.vehicle_id)
        if vehicle is None or vehicle.destroyed:
            return
        seats = vehicle.config.seats
        try:
            start = seats.index(entity.seat)
        except ValueError:
            return
        for offset in range(1, len(seats)):
            candidate = seats[(start + offset) % len(seats)]
            if candidate in vehicle.occupants:
                continue
            del vehicle.occupants[entity.seat]
            vehicle.occupants[candidate] = entity_id
            entity.seat = candidate
            is_gun_seat = vehicle.config.turreted and candidate == vehicle.config.weapon_seat
            entity.facing = vehicle.turret_facing if is_gun_seat else vehicle.facing
            self._pending_events.append(
                {
                    "type": "switched_seat",
                    "entity_id": entity_id,
                    "vehicle_id": vehicle.vehicle_id,
                    "seat": candidate,
                }
            )
            return

    def _handle_exit_vehicle(self, entity_id: int) -> None:
        entity = self.world.entities.get(entity_id)
        if entity is None or entity.vehicle_id is None:
            return
        vehicle_id = entity.vehicle_id
        self._vacate_seat(entity)
        self._pending_events.append(
            {
                "type": "exited_vehicle",
                "entity_id": entity_id,
                "vehicle_id": vehicle_id,
                "x": entity.x,
                "y": entity.y,
                "z": entity.z,
            }
        )

    def _vacate_seat(self, entity: Entity) -> None:
        """Clear both sides of the seat relationship. Used for a normal
        exit, an occupant's death, and a destroyed vehicle ejecting
        everyone -- always the same bookkeeping regardless of why.

        Whatever the reason, the entity is left *falling* if the vehicle
        was above the ground: its z rides the vehicle's, so a mid-air
        exit otherwise strands a player floating at altitude with gravity
        never applied (nothing else flags an entity airborne). No fall
        damage exists in Tier 1 -- the point is that you come down."""
        if entity.vehicle_id is None:
            return
        vehicle = self.vehicles.vehicles.get(entity.vehicle_id)
        if vehicle is not None:
            seat = vehicle.seat_for(entity.entity_id)
            if seat is not None:
                del vehicle.occupants[seat]
        entity.vehicle_id = None
        entity.seat = None
        entity.vz = 0.0
        entity.airborne = True

    def _spawn_smoke(self, outcome, config) -> None:
        cloud = SmokeCloud(
            cloud_id=self._next_cloud_id,
            x=outcome.x,
            y=outcome.y,
            z=outcome.z,
            radius=config.smoke_radius,
            expires_at=time.monotonic() + (config.smoke_duration or 0) / 1000.0,
        )
        self.smoke.append(cloud)
        self._next_cloud_id += 1
        self._pending_events.append(
            {
                "type": "smoke_spawned",
                "weapon_id": config.weapon_id,
                "cloud_id": cloud.cloud_id,
                "x": cloud.x,
                "y": cloud.y,
                "z": cloud.z,
                "radius": cloud.radius,
            }
        )

    def _expire_smoke(self) -> None:
        now = time.monotonic()
        for cloud in [c for c in self.smoke if now >= c.expires_at]:
            self.smoke.remove(cloud)
            self._pending_events.append(
                {
                    "type": "smoke_cleared",
                    "cloud_id": cloud.cloud_id,
                    "x": cloud.x,
                    "y": cloud.y,
                    "z": cloud.z,
                }
            )

    def _apply_stun(self, target: Entity, stun_ms: float) -> None:
        """Disorient an entity for a while. The event is what the client
        turns into the actual experience -- a stun nobody can hear is
        indistinguishable from the game freezing."""
        if stun_ms <= 0:
            return
        now = time.monotonic()
        until = now + stun_ms / 1000.0
        # Never shorten an existing stun: a second flash should not be a
        # way to rescue someone from the first.
        target.stunned_until = max(target.stunned_until or 0.0, until)
        self._pending_events.append(
            {
                "type": "stunned",
                "entity_id": target.entity_id,
                "duration_ms": stun_ms,
                "x": target.x,
                "y": target.y,
                "z": target.z,
            }
        )

    def _apply_hit(self, target: Entity, damage: float, attacker_id: int | None) -> None:
        """Damage one entity and emit the resulting events. Shared by
        hitscan, projectile impacts and blasts so kill bookkeeping (stats,
        respawn timer, kill feed) can't drift between them."""
        result = apply_damage(target, damage)
        self._pending_events.append(
            {
                "type": "damage",
                "entity_id": target.entity_id,
                "shooter_id": attacker_id,
                "damage": damage,
                "hp": target.hp,
            }
        )
        if not result.killed:
            return

        target.respawn_at = time.monotonic() + self.respawn_delay
        self._pending_events.append(
            {"type": "death", "entity_id": target.entity_id, "killer_id": attacker_id}
        )
        attacker = self.world.entities.get(attacker_id) if attacker_id is not None else None
        if attacker is not None and attacker.player_id and target.player_id:
            self._tally_kill(attacker, target)
            xp_awarded = self._award_kill_xp(attacker)
            asyncio.create_task(
                self._record_kill_stats(attacker.player_id, target.player_id, xp_awarded)
            )

    def _tally_kill(self, attacker: Entity, target: Entity) -> None:
        """Bump the per-connection stat caches the stats hotkey reads, so
        the numbers move the instant the kill lands rather than whenever
        the DB write happens to commit."""
        self.player_kills[attacker.entity_id] = self.player_kills.get(attacker.entity_id, 0) + 1
        self.player_deaths[target.entity_id] = self.player_deaths.get(target.entity_id, 0) + 1

    def _award_kill_xp(self, attacker: Entity) -> int:
        """Credit a kill's XP to the attacker's session total and announce
        any rank it crossed. Returns the amount awarded (0 when
        progression is off -- no content/ranks.json, or kill_xp 0).

        The rank-up is a *personal* announcement, not a world event: it
        goes straight to the attacker's client as speech, so it needs no
        interest filtering and nobody else hears their own grind celebrated
        at them. Crossing several thresholds in one kill (a huge kill_xp
        edit, or an admin grant) announces the rank landed on, not each
        rung -- "Promoted to Captain" once beats a recited ladder."""
        if self.rank_ladder is None or self.kill_xp <= 0:
            return 0
        before = self.rank_ladder.rank_for(self.player_xp.get(attacker.entity_id, 0))
        new_xp = self.player_xp.get(attacker.entity_id, 0) + self.kill_xp
        self.player_xp[attacker.entity_id] = new_xp
        after = self.rank_ladder.rank_for(new_xp)
        if after.name != before.name:
            asyncio.create_task(
                self._send_announce(
                    attacker.entity_id,
                    Announce(
                        kind="rank_up",
                        text=promotion_message(after),
                        data={
                            "rank": after.name,
                            "xp": new_xp,
                            "topped_out": self.rank_ladder.next_rank(new_xp) is None,
                        },
                    ),
                )
            )
        return self.kill_xp

    def _resolve_explosives(self, dt: float, now: float | None = None) -> None:
        """Advance in-flight projectiles and armed deployables, turning
        their outcomes into damage and audible events."""
        entities = list(self.world.entities.values())
        outcomes = self.projectiles.step(entities, self.world.map_data, dt)
        outcomes += self.deployables.step(entities, self.world.map_data, now)

        for projectile in self.projectiles.projectiles.values():
            if projectile.landed_this_step:
                self._pending_events.append(
                    {
                        "type": "projectile_landed",
                        "projectile_id": projectile.projectile_id,
                        "weapon_id": projectile.config.weapon_id,
                        "x": projectile.x,
                        "y": projectile.y,
                        "z": projectile.z,
                    }
                )

        for outcome in outcomes:
            if outcome.kind == "detonated":
                self._pending_events.append(
                    {
                        "type": "explosion",
                        "weapon_id": outcome.projectile.config.weapon_id,
                        "x": outcome.x,
                        "y": outcome.y,
                        "z": outcome.z,
                        "radius": outcome.projectile.blast_radius,
                    }
                )
            elif outcome.kind == "expired":
                self._pending_events.append(
                    {
                        "type": "projectile_expired",
                        "projectile_id": outcome.projectile.projectile_id,
                        "weapon_id": outcome.projectile.config.weapon_id,
                        "x": outcome.x,
                        "y": outcome.y,
                        "z": outcome.z,
                    }
                )
            config = outcome.projectile.config
            if outcome.kind == "detonated" and config.smoke_radius:
                self._spawn_smoke(outcome, config)
            for target in outcome.stunned:
                self._apply_stun(target, outcome.projectile.stun_time)
            for target, damage in outcome.hits:
                self._apply_hit(target, damage, attacker_id=outcome.projectile.owner_id)
            if outcome.kind == "detonated":
                self._damage_nearby_vehicles(outcome)

    def _damage_nearby_vehicles(self, outcome) -> None:
        """Vehicles take blast damage only in Tier 1 -- no direct hitscan
        targeting of vehicles yet (README §7c full damage model is a
        follow-up)."""
        projectile = outcome.projectile
        hits = vehicles_in_blast(
            list(self.vehicles.vehicles.values()),
            outcome.x,
            outcome.y,
            outcome.z,
            projectile.blast_radius,
            projectile.min_damage,
            projectile.max_damage,
            self.world.map_data,
        )
        for vehicle, damage in hits:
            destroyed = vehicle.apply_damage(damage)
            self._pending_events.append(
                {
                    "type": "vehicle_damage",
                    "vehicle_id": vehicle.vehicle_id,
                    "vehicle_type": vehicle.config.vehicle_id,
                    "damage": damage,
                    "hp": vehicle.hp,
                    "x": vehicle.x,
                    "y": vehicle.y,
                    "z": vehicle.z,
                }
            )
            if destroyed:
                self._pending_events.append(
                    {
                        "type": "vehicle_destroyed",
                        "vehicle_id": vehicle.vehicle_id,
                        "vehicle_type": vehicle.config.vehicle_id,
                        "x": vehicle.x,
                        "y": vehicle.y,
                        "z": vehicle.z,
                    }
                )
                for entity_id in list(vehicle.occupants.values()):
                    entity = self.world.entities.get(entity_id)
                    if entity is not None:
                        self._vacate_seat(entity)

    async def _record_kill_stats(
        self, killer_player_id: str, victim_player_id: str, xp_awarded: int = 0
    ) -> None:
        async with async_session() as session:
            stats = StatsRepo(session)
            await stats.record_kill(uuid.UUID(killer_player_id))
            await stats.record_death(uuid.UUID(victim_player_id))
            if xp_awarded > 0:
                await stats.add_xp(uuid.UUID(killer_player_id), xp_awarded)

    # -- chat/social (Phase 1.13) ------------------------------------

    async def _send_announce(self, entity_id: int, announce: Announce) -> None:
        connection = self.clients.get(entity_id)
        if connection is None:
            return
        try:
            await connection.send(announce)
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
        if len(text) > CHAT_MAX_LENGTH:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="chat_error",
                    text=f"Message too long. The limit is {CHAT_MAX_LENGTH} characters.",
                ),
            )
            return
        now = time.monotonic()
        last = self.chat_last_at.get(entity_id, 0.0)
        if now - last < CHAT_RATE_LIMIT_SECONDS:
            await self._send_announce(
                entity_id,
                Announce(kind="chat_error", text="Wait one second before chatting again."),
            )
            return
        self.chat_last_at[entity_id] = now
        muted_until = self.muted_until.get(entity_id, 0.0)
        if now < muted_until:
            await self._send_announce(
                entity_id,
                Announce(
                    kind="chat_error",
                    text=f"You are muted for another {muted_until - now:.0f} seconds.",
                ),
            )
            return
        sender_name = sender.username or f"player{entity_id}"
        scope = intent.data.get("scope")
        self._chat_log.append((sender_name, scope, text, now))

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
            await self._emit_global_chat(channel, announce)

        elif scope == "map":
            announce = Announce(
                kind="chat",
                text=f"Map {sender_name}: {text}",
                data={"scope": "map", "sender": sender_name, "sender_id": entity_id},
            )
            for recipient_id in recipients_for_map_chat(self.world.entities, entity_id):
                await self._send_announce(recipient_id, announce)

        elif scope == "staff":
            if not self._has_permission(entity_id, "staff_chat"):
                await self._send_announce(
                    entity_id,
                    Announce(kind="chat_error", text="Staff chat is staff-only."),
                )
                return
            announce = Announce(
                kind="chat",
                text=f"Staff {sender_name}: {text}",
                data={"scope": "staff", "sender": sender_name, "sender_id": entity_id},
            )
            for recipient_id in list(self.clients):
                if self._has_permission(recipient_id, "staff_chat"):
                    await self._send_announce(recipient_id, announce)

        elif scope == "squad":
            squad = self.squads.squad_of(entity_id)
            if squad is None:
                await self._send_announce(
                    entity_id,
                    Announce(kind="chat_error", text="You are not in a squad."),
                )
                return
            announce = Announce(
                kind="chat",
                text=f"Squad {sender_name}: {text}",
                data={"scope": "squad", "sender": sender_name, "sender_id": entity_id},
            )
            for member_id in squad.member_list():
                await self._send_announce(member_id, announce)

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

    # -- squads (Phase 4.3) ---------------------------------------------

    def _entity_display_name(self, entity_id: int) -> str:
        entity = self.world.entities.get(entity_id)
        return (entity.username or f"player {entity_id}") if entity is not None else f"player {entity_id}"

    async def _handle_squad(self, entity_id: int, intent: Intent) -> None:
        """Squad actions: create/invite/accept/decline/leave/kick/disband/
        status. Every refusal carries a spoken reason -- pressing accept
        with nothing pending has to say so, not sound like a dead key."""
        action = str(intent.data.get("action", "")).strip().lower()
        target = str(intent.data.get("target", "")).strip()
        try:
            if action == "create":
                await self._squad_create(entity_id, str(intent.data.get("name", "")))
            elif action == "status":
                await self._squad_status(entity_id)
            elif action in ("invite", "kick") and target:
                await self._squad_member_action(entity_id, action, target)
            elif action in ("accept", "decline", "leave", "disband"):
                await self._squad_self_action(entity_id, action)
            else:
                await self._send_announce(
                    entity_id,
                    Announce(kind="squad_error", text=f"Unknown squad action: {action or 'none'}."),
                )
        except SquadError as exc:
            await self._send_announce(entity_id, Announce(kind="squad_error", text=str(exc)))

    async def _squad_create(self, entity_id: int, name: str) -> None:
        squad = self.squads.create(entity_id, name)
        await self._send_announce(
            entity_id,
            Announce(
                kind="squad",
                text=f"Squad '{squad.name}' created. Invite players with /sq invite name.",
                data={"event": "created", "squad_id": squad.squad_id, "squad": squad.name},
            ),
        )

    async def _squad_member_action(self, entity_id: int, action: str, target_name: str) -> None:
        """Leader-only actions aimed at another player."""
        squad = self.squads.squad_of(entity_id)
        if squad is None:
            raise SquadError("You are not in a squad.")
        target_id = self._entity_id_for_username(target_name)
        if target_id is None:
            raise SquadError(f"{target_name} is not online.")
        if action == "invite":
            invited_squad, invited_id = self.squads.invite(squad.squad_id, entity_id, target_id)
            await self._send_announce(
                entity_id,
                Announce(
                    kind="squad",
                    text=f"Invited {target_name} to the squad.",
                    data={"event": "invited", "target": target_name},
                ),
            )
            await self._send_announce(
                invited_id,
                Announce(
                    kind="squad",
                    text=(
                        f"{self._entity_display_name(entity_id)} invites you to join squad "
                        f"'{invited_squad.name}'. Press Y to accept or N to decline."
                    ),
                    data={"event": "invite_received", "squad": invited_squad.name},
                ),
            )
            return
        # kick
        outcome = self.squads.kick(squad.squad_id, entity_id, target_id)
        await self._send_announce(
            target_id,
            Announce(
                kind="squad",
                text=f"You were removed from squad '{outcome.squad.name}'.",
                data={"event": "kicked"},
            ),
        )
        await self._announce_departure(outcome, announce_departed=False)

    async def _squad_self_action(self, entity_id: int, action: str) -> None:
        if action == "accept":
            squad = self.squads.accept(entity_id)
            await self._send_announce(
                entity_id,
                Announce(
                    kind="squad",
                    text=f"You joined squad '{squad.name}'.",
                    data={"event": "joined", "squad": squad.name},
                ),
            )
            await self._announce_joined(squad, entity_id)
            return
        if action == "decline":
            squad = self.squads.decline(entity_id)
            await self._send_announce(
                entity_id,
                Announce(kind="squad", text="Invitation declined.", data={"event": "declined"}),
            )
            await self._send_announce(
                squad.leader_id,
                Announce(
                    kind="squad",
                    text=f"{self._entity_display_name(entity_id)} declined your invite.",
                    data={"event": "invite_declined"},
                ),
            )
            return
        if action == "leave":
            outcome = self.squads.leave(entity_id)
            await self._send_announce(
                entity_id,
                Announce(
                    kind="squad",
                    text=f"You left squad '{outcome.squad.name}'.",
                    data={"event": "left"},
                ),
            )
            await self._announce_departure(outcome)
            return
        # disband
        squad = self.squads.squad_of(entity_id)
        if squad is None:
            raise SquadError("You are not in a squad.")
        squad = self.squads.disband(squad.squad_id, entity_id)
        announce = Announce(
            kind="squad",
            text=f"Squad '{squad.name}' has been disbanded.",
            data={"event": "disbanded"},
        )
        for member_id in squad.member_list():
            await self._send_announce(member_id, announce)

    async def _announce_joined(self, squad, joined_id: int) -> None:
        """Everyone already in the squad hears about the newcomer."""
        announce = Announce(
            kind="squad",
            text=f"{self._entity_display_name(joined_id)} joined the squad.",
            data={"event": "member_joined"},
        )
        for member_id in squad.member_list():
            if member_id != joined_id:
                await self._send_announce(member_id, announce)

    async def _announce_departure(
        self, outcome: LeaveOutcome, announce_departed: bool = True
    ) -> None:
        """Tell the squad someone left (choice, kick, or dropped
        connection -- identical roster consequences). Skipped entirely
        when the squad disbanded: nobody remains to tell."""
        if outcome.squad_disbanded:
            return
        departed_name = self._entity_display_name(outcome.departed_id)
        reason_text = {
            "left": f"{departed_name} left the squad.",
            "kicked": f"{departed_name} was removed from the squad.",
            "disconnected": f"{departed_name} disconnected.",
        }[outcome.reason]
        if not announce_departed:
            reason_text = f"{departed_name} was removed from the squad."
        announce = Announce(kind="squad", text=reason_text, data={"event": "departed"})
        for member_id in outcome.squad.member_list():
            await self._send_announce(member_id, announce)
        if outcome.new_leader_id is not None:
            await self._send_announce(
                outcome.new_leader_id,
                Announce(
                    kind="squad",
                    text="You are now the squad leader.",
                    data={"event": "leadership"},
                ),
            )

    async def _squad_status(self, entity_id: int) -> None:
        """The readout that makes a squad navigable by ear: everyone's
        clock position, distance, and state, relative to the asker.
        Clock hours, not bearings -- "2 o'clock" points you the right way
        with no mental rotation."""
        squad = self.squads.squad_of(entity_id)
        if squad is None:
            raise SquadError("You are not in a squad.")
        viewer = self.world.entities.get(entity_id)
        if viewer is None:
            return
        parts: list[str] = []
        for member_id in squad.member_list():
            if member_id == entity_id:
                continue
            member = self.world.entities.get(member_id)
            if member is None:
                continue
            name = self._entity_display_name(member_id)
            if member.state is not EntityState.ALIVE:
                parts.append(f"{name}, down")
                continue
            hour = clock_position(viewer.x, viewer.y, member.x, member.y, viewer.facing)
            distance = round(get_2d_distance(viewer.x, viewer.y, member.x, member.y))
            parts.append(f"{name}, {hour} o'clock, {distance} meters")
        text = (
            f"Squad {squad.name}: " + ("; ".join(parts) if parts else "just you.")
        )
        await self._send_announce(
            entity_id, Announce(kind="squad_status", text=text, data={"squad": squad.name})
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

    def _stats_text(self, entity_id: int) -> tuple[str, dict]:
        """The spoken stats line + its data payload, from the per-
        connection caches. Pure enough to test without a client attached:
        the Announce wrapper around it is the only thing that touches the
        socket."""
        kills = self.player_kills.get(entity_id, 0)
        deaths = self.player_deaths.get(entity_id, 0)
        xp = self.player_xp.get(entity_id, 0)
        data: dict = {"kills": kills, "deaths": deaths, "xp": xp}
        if self.rank_ladder is None:
            text = f"{kills} kills, {deaths} deaths."
            return text, data
        rank = self.rank_ladder.rank_for(xp)
        data["rank"] = rank.name
        to_next = self.rank_ladder.xp_to_next(xp)
        if to_next is None:
            text = f"{kills} kills, {deaths} deaths. {xp:,} XP. Rank: {rank.name}."
        else:
            data["xp_to_next"] = to_next
            text = (
                f"{kills} kills, {deaths} deaths. {xp:,} XP. Rank: {rank.name}. "
                f"{to_next:,} XP to {self.rank_ladder.next_rank(xp).name}."
            )
        return text, data

    async def _handle_stats(self, entity_id: int) -> None:
        text, data = self._stats_text(entity_id)
        await self._send_announce(entity_id, Announce(kind="stats", text=text, data=data))

    async def _handle_leaderboard(self, entity_id: int, limit: int = 5) -> None:
        """Top players by kills. The one progression read that has to hit
        the DB (it spans every player, not this session's caches) -- and
        a down database answers with a spoken "unavailable" rather than
        silence, which would read exactly like a broken key."""
        try:
            async with async_session() as session:
                rows = await StatsRepo(session).top_by_kills(limit)
        except Exception:
            log.exception("leaderboard query failed")
            await self._send_announce(
                entity_id,
                Announce(kind="leaderboard", text="Stats are unavailable right now.", data={}),
            )
            return
        if not rows:
            await self._send_announce(
                entity_id,
                Announce(kind="leaderboard", text="No kills recorded yet.", data={"rows": []}),
            )
            return
        listing = ", ".join(f"{username} {kills}" for username, kills in rows)
        await self._send_announce(
            entity_id,
            Announce(
                kind="leaderboard",
                text=f"Top players by kills: {listing}.",
                data={"rows": [{"username": u, "kills": k} for u, k in rows]},
            ),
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
                self._equip_spawn_kit(entity.entity_id)
                self._pending_events.append({"type": "respawn", "entity_id": entity.entity_id})

    def _visible_entities(self, viewer: Entity) -> list[Entity]:
        """Everything one client's StateDelta carries: the interest-radius
        set, plus squad mates at any range.

        Squad mates are README §4's "explicitly tracked" exception -- the
        status hotkey needs their position wherever they are. Distant
        footsteps still attenuate to silence on the audio side; this
        widens what a client *knows*, not what it hears up close."""
        effective = viewer
        spectated = self.spectating.get(viewer.entity_id)
        if spectated is not None:
            spectated_entity = self.world.entities.get(spectated)
            if spectated_entity is not None:
                # §5.4: spectating borrows the target's whole viewpoint
                # -- interest radius, squad tracking, everything. An
                # audio first-person view of someone else's fight.
                effective = spectated_entity
        visible = [
            e
            for e in self.interest.visible_to(effective)
            if e.entity_id == viewer.entity_id or e.entity_id not in self.invisible
        ]
        squad = self.squads.squad_of(effective.entity_id)
        if squad is not None:
            known = {e.entity_id for e in visible}
            for member_id in squad.member_list():
                if member_id not in known:
                    member = self.world.entities.get(member_id)
                    if member is not None:
                        visible.append(member)
        return visible

    def _event_visible_to(self, event: dict, viewer: Entity, visible_ids: set[int]) -> bool:
        """Interest filtering for one event (Phase 1.4, extended in 2.2).

        Entity-anchored events follow their entity. Explosions and
        projectiles belong to a *place*, not an entity -- an explosion
        whose thrower is out of range still has to be heard, or the blast
        that kills you arrives silently.
        """
        if event.get("entity_id") in visible_ids:
            return True
        if "x" not in event or "y" not in event:
            return False
        distance = get_2d_distance(viewer.x, viewer.y, event["x"], event["y"])
        # An explosion is audible well beyond its damage radius.
        return distance <= self.interest.radius + event.get("radius", 0.0)

    async def tick_loop(self) -> None:
        interval = 1 / TICK_HZ
        while True:
            await asyncio.sleep(interval)
            self.world.gravity_tick(interval)
            self.world.reset_tick_budgets()
            # Airborne fixed-wing keep moving whether or not the pilot is
            # sending intents (vehicle.py) -- before events are collected,
            # so a takeoff/landing this tick is broadcast with it.
            self.vehicles.step(interval, self.world)
            self._pending_events.extend(self.vehicles.drain_events())
            self._resolve_explosives(interval)
            self._process_reloads()
            self._expire_smoke()
            self._process_respawns()
            if self.lootsim is not None:
                self.lootsim.step()
            events, self._pending_events = self._pending_events, []
            if not self.clients:
                continue

            self.interest.rebuild(self.world.entities.values())
            for viewer_id, connection in list(self.clients.items()):
                state = self._build_delta(viewer_id, events)
                if state is None:
                    continue  # idle suppression: nothing changed for this viewer
                try:
                    await connection.send(state)
                except (ConnectionResetError, OSError):
                    pass

    def _build_delta(self, viewer_id: int, events: list[dict]) -> StateDelta | None:
        """One viewer's delta under the Phase 3.5 shaping rules: entities
        are change-tracked per viewer (only movers go out; anyone who
        left interest range is named in `removed`), capped nearest-first
        with the overflow deferred a tick, and the whole send is skipped
        when nothing at all changed since the last one -- a quiet world
        sends zero bytes. A heartbeat re-sends everything at least once
        per DELTA_HEARTBEAT_S so a lost packet self-heals."""
        viewer = self.world.entities.get(viewer_id)
        if viewer is None:
            return None
        visible = self._visible_entities(viewer)
        visible_ids = {e.entity_id for e in visible}
        anchor = self.world.entities.get(
            self.spectating.get(viewer.entity_id, viewer.entity_id), viewer
        )
        loot_piles = self.lootsim.piles.values() if self.lootsim is not None else ()
        smoke_states = [
            c.state()
            for c in self.smoke
            if get_2d_distance(anchor.x, anchor.y, c.x, c.y) <= self.interest.radius + c.radius
        ]
        vehicle_states = [
            v.state()
            for v in self.vehicles.vehicles.values()
            if get_2d_distance(anchor.x, anchor.y, v.x, v.y) <= self.interest.radius
        ]
        loot_states = [
            p.state()
            for p in loot_piles
            if get_2d_distance(anchor.x, anchor.y, p.x, p.y) <= self.interest.radius
        ]
        visible_events = [ev for ev in events if self._event_visible_to(ev, viewer, visible_ids)]

        now = time.monotonic()
        last_full = self._delta_heartbeat.get(viewer_id, 0.0)
        full_refresh = now - last_full >= DELTA_HEARTBEAT_S
        cache = self._delta_cache.setdefault(viewer_id, {})

        tracked = self._tracked_entity_ids(viewer.entity_id)
        by_distance = sorted(visible, key=lambda e: get_2d_distance(anchor.x, anchor.y, e.x, e.y))
        entities_out: list[dict] = []
        new_cache: dict[int, tuple | None] = {}
        for entity in by_distance:
            signature = (
                entity.x,
                entity.y,
                entity.z,
                entity.facing,
                entity.hp,
                entity.state.value,
            )
            unseen = entity.entity_id not in cache
            if unseen:
                cache[entity.entity_id] = None  # first sighting: treat as changed
            if not unseen and not full_refresh and cache[entity.entity_id] == signature:
                new_cache[entity.entity_id] = signature
                continue
            if (
                not full_refresh
                and len(entities_out) >= DELTA_MAX_ENTITIES
                and entity.entity_id not in tracked
            ):
                # Budget spent: poison the slot so the next tick treats
                # this entity as changed and it goes out then -- a rank
                # cap here would starve the same furthest entities
                # forever (they'd stay "deferred" every tick).
                new_cache[entity.entity_id] = None
                continue
            entities_out.append(entity.to_state())
            new_cache[entity.entity_id] = signature
        removed = [entity_id for entity_id in cache if entity_id not in new_cache]
        self._delta_cache[viewer_id] = new_cache

        vehicle_sig = self._list_signature(vehicle_states)
        smoke_sig = self._list_signature(smoke_states)
        loot_sig = self._list_signature(loot_states)
        unchanged = (
            not entities_out
            and not removed
            and not visible_events
            and vehicle_sig == self._section_sigs.get((viewer_id, "vehicles"))
            and smoke_sig == self._section_sigs.get((viewer_id, "smoke"))
            and loot_sig == self._section_sigs.get((viewer_id, "loot"))
        )
        if unchanged and not full_refresh:
            return None
        self._delta_heartbeat[viewer_id] = now
        self._section_sigs[(viewer_id, "vehicles")] = vehicle_sig
        self._section_sigs[(viewer_id, "smoke")] = smoke_sig
        self._section_sigs[(viewer_id, "loot")] = loot_sig
        return StateDelta(
            entities=entities_out if not full_refresh else [e.to_state() for e in by_distance],
            events=visible_events,
            smoke=smoke_states,
            vehicles=vehicle_states,
            loot=loot_states,
            removed=removed,
        )

    def _tracked_entity_ids(self, viewer_id: int) -> set[int]:
        """Ids that must never be starved by the per-delta cap: your own
        entity (your client's dead-reckoning input) and squad mates
        (always interest-tracked, 4.3)."""
        tracked = {viewer_id}
        squad_members = self._squad_members_of(viewer_id)
        tracked.update(squad_members)
        return tracked

    def _squad_members_of(self, viewer_id: int) -> set[int]:
        squad = self.squads.squad_of(viewer_id)
        return set(squad.members) - {viewer_id} if squad else set()

    @staticmethod
    def _list_signature(states: list[dict]) -> tuple:
        return tuple(sorted((state.get("id"), repr(sorted(state.items()))) for state in states))

    async def start(self, host: str = HOST, port: int = PORT) -> asyncio.Server:
        """Bind and start listening/ticking without blocking (used by tests)."""
        server = await asyncio.start_server(self.handle_client, host, port)
        bound_port = server.sockets[0].getsockname()[1]
        log.info("listening on %s:%d, map %s", host, bound_port, self.world.map_data.name)
        self.start_ticking()
        return server

    def start_ticking(self) -> None:
        """The sim without the accept loop -- a zone worker runs this
        (its players arrive over the IPC bus, not TCP), plus the
        single-process default where start() does both."""
        self._tick_task = asyncio.create_task(self.tick_loop())
        self._role_seed_task = asyncio.create_task(self._seed_staff_roles())

    async def stop(self, server: asyncio.Server) -> None:
        if self._tick_task is not None:
            self._tick_task.cancel()
        if self._role_seed_task is not None:
            self._role_seed_task.cancel()
        server.close()
        await server.wait_closed()

    async def _seed_staff_roles(self) -> None:
        """Upsert the shipped role catalog into Postgres (5.1). The file
        is the source of truth; the DB only stores per-player role ids.
        Best effort -- a database-less server still boots, everyone just
        resolves to the default player role (fail-closed at login)."""
        try:
            async with async_session() as session:
                await StaffRepo(session).seed_roles(self.content.roles.as_tuples())
            log.info("staff roles seeded (%d roles)", len(self.content.roles.roles))
        except Exception:  # noqa: BLE001 -- best effort; any failure means default roles
            log.warning("staff role seed skipped (database unavailable)")

    async def run(self, host: str = HOST, port: int = PORT) -> None:
        server = await self.start(host, port)
        async with server:
            await server.serve_forever()


def main() -> None:
    config = ServerUpdateConfig.from_env()
    if config.base_url:
        # 6.3: apply a pending server update before binding, so players
        # never connect to a build that's about to restart underneath
        # them. Bounded by the updater's own timeouts; a dead host just
        # logs and boots the current build.
        applied = run_server_update_flow(config, narrate=lambda text: log.info("%s", text))
        if applied:
            return  # relaunch_process re-exec'd us with the new build
    asyncio.run(Server().run())


if __name__ == "__main__":
    main()
