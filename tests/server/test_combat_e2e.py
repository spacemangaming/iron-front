"""Phase 1 exit test (IMPLEMENTATION_PLAN.md): two clients on one map,
one kills the other, the loser respawns, and stats land in Postgres.
"""
from __future__ import annotations

import asyncio
import uuid

from iron_front.common.crypto import SecureChannel, read_secure_message, send_secure_message
from iron_front.common.protocol import Announce, Intent, StateDelta
from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.db.repo.stats import StatsRepo
from iron_front.server.entity import EntityState
from tests.server.test_end_to_end import _register


async def _drain_events(reader, channel: SecureChannel, duration: float = 0.4) -> list[dict]:
    """Read StateDeltas for a fixed wall-clock window, returning the union
    of their events. The tick loop broadcasts at 20Hz *unconditionally*
    (even with nothing to report), so a "wait until quiet" strategy would
    never time out -- there's always another message within any short gap.
    A fixed deadline is the only thing that reliably terminates. Reading
    only one message per check was tried first and falls behind (the
    reader accumulates a backlog faster than one-at-a-time draining can
    keep up), so this always fully drains up to the deadline.

    Non-StateDelta messages (e.g. a rank_up Announce, Phase 4.1) are
    skipped rather than asserted against -- this helper only ever cared
    about StateDelta.events; a caller that needs an Announce should read
    for it explicitly (see test_chat_e2e.py's _next_announce)."""
    events: list[dict] = []
    loop = asyncio.get_event_loop()
    deadline = loop.time() + duration
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return events
        try:
            message = await asyncio.wait_for(read_secure_message(reader, channel), timeout=remaining)
        except TimeoutError:
            return events
        if not isinstance(message, StateDelta):
            continue
        events.extend(message.events)


async def _drain_messages(reader, channel: SecureChannel, duration: float = 0.4) -> list:
    """Like _drain_events, but returns every raw message (StateDelta and
    Announce alike) instead of just StateDelta.events -- for a caller that
    needs to notice an Announce (e.g. rank_up) without losing the
    tick-loop-draining behavior _drain_events already gets right."""
    messages: list = []
    loop = asyncio.get_event_loop()
    deadline = loop.time() + duration
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return messages
        try:
            message = await asyncio.wait_for(read_secure_message(reader, channel), timeout=remaining)
        except TimeoutError:
            return messages
        messages.append(message)


async def test_one_player_kills_another_and_respawns_with_stats(
    running_server_fast_respawn, db_session
):
    server_obj, port = running_server_fast_respawn
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, welcome_a = await _register(port, name_a)
    reader_b, writer_b, channel_b, welcome_b = await _register(port, name_b)
    id_a, id_b = welcome_a.data["entity_id"], welcome_b.data["entity_id"]

    try:
        entity_a = server_obj.world.entities[id_a]
        entity_b = server_obj.world.entities[id_b]
        # Put b directly north of a, in range and dead ahead of a's facing.
        entity_b.x, entity_b.y = entity_a.x, entity_a.y + 5.0
        entity_a.facing = 0.0  # north

        # respawn_delay on this fixture's server is only 0.3s -- shorter
        # than one drain window -- so death and respawn are usually seen in
        # the same batch. Accumulate events across iterations and check for
        # both, rather than trying to catch entity_b in the DEAD state at a
        # paused instant (racy: it can respawn before the next line runs).
        died = False
        respawned = False
        for _ in range(15):
            await send_secure_message(writer_a, Intent(kind="fire"), channel_a)
            # both readers drain concurrently so b's buffer doesn't fall
            # behind and create write backpressure on the server side.
            events, _ = await asyncio.gather(
                _drain_events(reader_a, channel_a, duration=0.4),
                _drain_events(reader_b, channel_b, duration=0.4),
            )
            if any(ev["type"] == "death" and ev["entity_id"] == id_b for ev in events):
                died = True
            if any(ev["type"] == "respawn" and ev["entity_id"] == id_b for ev in events):
                respawned = True
            if died and respawned:
                break
        assert died, "b was never killed within the attempt budget"
        assert respawned, "b never respawned"
        assert entity_b.state is EntityState.ALIVE
        assert entity_b.hp == 100

        # Stats: confirm the kill/death actually landed in Postgres, not
        # just in-memory (the async stat write races the test slightly, so
        # poll briefly rather than asserting immediately).
        stats_repo = StatsRepo(db_session)
        killer_player_id = uuid.UUID(entity_a.player_id)
        victim_player_id = uuid.UUID(entity_b.player_id)
        for _ in range(20):
            # The kill/death write lands via a *different* session
            # (Server._record_kill_stats' own async_session()); without
            # expiring, db_session's identity map would keep serving the
            # PlayerStats object as it looked on the first SELECT.
            db_session.expire_all()
            killer_stats = await stats_repo.get(killer_player_id)
            victim_stats = await stats_repo.get(victim_player_id)
            if killer_stats.kills >= 1 and victim_stats.deaths >= 1:
                break
            await asyncio.sleep(0.1)
        assert killer_stats.kills >= 1
        assert victim_stats.deaths >= 1
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_shot_fired_event_emitted_on_both_hit_and_miss(running_server, db_session):
    """Regression test: shot_fired used to only be emitted on a miss --
    a successful hit skipped straight to damage/death, so a landed shot
    never played a gunshot sound at all."""
    server_obj, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, welcome_a = await _register(port, name_a)
    _reader_b, writer_b, _channel_b, welcome_b = await _register(port, name_b)
    id_a, id_b = welcome_a.data["entity_id"], welcome_b.data["entity_id"]

    try:
        entity_a = server_obj.world.entities[id_a]
        entity_b = server_obj.world.entities[id_b]

        # Fire with b far out of range/facing -- guaranteed miss.
        entity_a.facing = 0.0
        await send_secure_message(writer_a, Intent(kind="fire"), channel_a)
        miss_events = await _drain_events(reader_a, channel_a, duration=0.4)
        miss_shots = [ev for ev in miss_events if ev["type"] == "shot_fired"]
        assert len(miss_shots) == 1
        assert miss_shots[0]["entity_id"] == id_a
        assert "weapon_id" in miss_shots[0]
        assert not any(ev["type"] == "damage" for ev in miss_events)

        # Now put b directly in front of a and fire again -- guaranteed hit.
        # (wait out the weapon's fire_interval cooldown from the first shot)
        entity_b.x, entity_b.y = entity_a.x, entity_a.y + 5.0
        await asyncio.sleep(0.4)
        await send_secure_message(writer_a, Intent(kind="fire"), channel_a)
        hit_events = await _drain_events(reader_a, channel_a, duration=0.4)
        hit_shots = [ev for ev in hit_events if ev["type"] == "shot_fired"]
        assert len(hit_shots) == 1, "a landed hit must still emit shot_fired"
        assert any(ev["type"] == "damage" for ev in hit_events)
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_kill_xp_ranks_up_and_stats_intent_reports_it(
    running_server_fast_respawn, db_session
):
    """Phase 4.1 exit path: five kills at kill_xp 100 cross Recruit ->
    Private (500 XP), the killer hears "Promoted to Private.", the stats
    intent reports the new rank from the session caches, and the XP lands
    in Postgres next to the kill."""
    server_obj, port = running_server_fast_respawn
    name_a = f"xp_{uuid.uuid4().hex[:12]}"
    name_b = f"xp_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, welcome_a = await _register(port, name_a)
    reader_b, writer_b, channel_b, welcome_b = await _register(port, name_b)
    id_a, id_b = welcome_a.data["entity_id"], welcome_b.data["entity_id"]

    try:
        # New accounts start at the ladder's bottom with a known welcome.
        assert welcome_a.data["xp"] == 0
        assert welcome_a.data["rank"] == "Recruit"

        entity_a = server_obj.world.entities[id_a]
        entity_b = server_obj.world.entities[id_b]
        entity_a.facing = 0.0

        rank_up_seen = False
        for _ in range(40):
            if entity_b.state is EntityState.ALIVE:
                entity_b.x, entity_b.y = entity_a.x, entity_a.y + 5.0
                await send_secure_message(writer_a, Intent(kind="fire"), channel_a)
            # rank_up arrives as its own Announce (Phase 4.1), not a
            # StateDelta event -- _drain_events only ever collects the
            # latter, so it's read raw here; reader_b is still drained
            # in parallel purely to keep its socket from backing up.
            messages_a, _ = await asyncio.gather(
                _drain_messages(reader_a, channel_a, duration=0.35),
                _drain_events(reader_b, channel_b, duration=0.35),
            )
            if any(
                isinstance(m, Announce) and m.kind == "rank_up" for m in messages_a
            ):
                rank_up_seen = True
                break
        assert rank_up_seen, "no rank_up announce after the five-kill grind"
        assert server_obj.player_xp[id_a] >= 500

        # The stats intent reads the session caches -- ask over the wire
        # and look for the promoted rank in the reply.
        await send_secure_message(writer_a, Intent(kind="stats"), channel_a)
        saw_stats = False
        for _ in range(5):
            message = await read_secure_message(reader_a, channel_a)
            if isinstance(message, Announce) and message.kind == "stats":
                assert "Private" in message.text
                saw_stats = True
                break
        assert saw_stats

        # ...and the XP is persisted next to the kill (async write: poll).
        stats_repo = StatsRepo(db_session)
        killer_player_id = uuid.UUID(entity_a.player_id)
        for _ in range(20):
            db_session.expire_all()
            killer_stats = await stats_repo.get(killer_player_id)
            if killer_stats is not None and killer_stats.xp >= 500:
                break
            await asyncio.sleep(0.1)
        assert killer_stats.xp >= 500
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()
