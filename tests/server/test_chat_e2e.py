"""Phase 1.13 exit tests: global chat (language-channel scoped), map
chat (100m proximity), private messages, and the online-players/uptime/
ping status queries, all checked over the real network path (real
server, real handshake) rather than by calling Server internals
directly.
"""
from __future__ import annotations

import asyncio
import uuid

from iron_front.common.crypto import send_secure_message
from iron_front.common.protocol import Announce, Intent
from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.main import CHAT_RATE_LIMIT_SECONDS
from tests.server.test_end_to_end import _register


async def _next_announce(reader, channel, kind: str, timeout: float = 5) -> Announce:
    """Skip the tick loop's unconditional StateDelta chatter and return
    the next Announce of the given kind.

    `timeout` bounds the whole wait, not each individual read: the loop
    below discards non-matching messages (StateDelta chatter, unrelated
    Announces) one at a time, so an unbounded per-read timeout would let
    it spin for as long as *something* keeps arriving within every window
    -- observed live as a ~70-minute hang (2026-09-15) when the expected
    Announce never actually came and the tick loop's own heartbeat
    traffic kept resetting the clock forever."""
    from iron_front.common.crypto import read_secure_message

    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError(f"no {kind!r} announce within {timeout}s")
        message = await asyncio.wait_for(read_secure_message(reader, channel), timeout=remaining)
        if isinstance(message, Announce) and message.kind == kind:
            return message


async def test_global_chat_reaches_same_channel_only(running_server, db_session):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"
    name_c = f"e2e_{uuid.uuid4().hex[:12]}"

    _reader_a, writer_a, channel_a, _ = await _register(port, name_a)
    reader_b, writer_b, channel_b, _ = await _register(port, name_b)
    reader_c, writer_c, channel_c, _ = await _register(port, name_c)

    try:
        # b switches to the Spanish channel; a and c stay on the English
        # default -- a's Spanish message should reach only b.
        await send_secure_message(
            writer_b,
            Intent(kind="chat", data={"scope": "global", "channel": "es", "text": "hola"}),
            channel_b,
        )
        # drain b's own message before the one we care about
        await _next_announce(reader_b, channel_b, "chat")

        await send_secure_message(
            writer_a,
            Intent(kind="chat", data={"scope": "global", "channel": "es", "text": "hey"}),
            channel_a,
        )
        heard = await _next_announce(reader_b, channel_b, "chat")
        assert "hey" in heard.text
        assert name_a in heard.text
        assert "Spanish" in heard.text

        # c never joined the Spanish channel and must not receive it.
        try:
            unexpected = await asyncio.wait_for(_next_announce(reader_c, channel_c, "chat"), 0.5)
        except TimeoutError:
            unexpected = None
        assert unexpected is None
    finally:
        for w in (writer_a, writer_b, writer_c):
            w.close()
        for name in (name_a, name_b, name_c):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_map_chat_reaches_only_nearby_players(running_server, db_session):
    server_obj, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, welcome_a = await _register(port, name_a)
    reader_b, writer_b, channel_b, welcome_b = await _register(port, name_b)
    id_a, id_b = welcome_a.data["entity_id"], welcome_b.data["entity_id"]

    try:
        entity_a = server_obj.world.entities[id_a]
        entity_b = server_obj.world.entities[id_b]
        entity_b.x, entity_b.y = entity_a.x + 500.0, entity_a.y  # far away

        await send_secure_message(
            writer_a, Intent(kind="chat", data={"scope": "map", "text": "anyone near?"}), channel_a
        )
        heard = await _next_announce(reader_a, channel_a, "chat")
        assert "anyone near?" in heard.text

        try:
            unexpected = await asyncio.wait_for(_next_announce(reader_b, channel_b, "chat"), 0.5)
        except TimeoutError:
            unexpected = None
        assert unexpected is None

        # a's own second message would otherwise land inside
        # CHAT_RATE_LIMIT_SECONDS of the first and get silently rejected
        # as a chat_error (not a chat) -- neither _next_announce call
        # below would ever see it, and (before that call had its own
        # overall deadline) that meant spinning for as long as the tick
        # loop's own chatter kept arriving (observed live: ~70 minutes).
        await asyncio.sleep(CHAT_RATE_LIMIT_SECONDS)

        # Now bring b into range -- the next map message should reach both.
        entity_b.x, entity_b.y = entity_a.x + 5.0, entity_a.y
        await send_secure_message(
            writer_a, Intent(kind="chat", data={"scope": "map", "text": "hello nearby"}), channel_a
        )
        heard_a = await _next_announce(reader_a, channel_a, "chat")
        heard_b = await _next_announce(reader_b, channel_b, "chat")
        assert "hello nearby" in heard_a.text
        assert "hello nearby" in heard_b.text
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_private_message_reaches_only_target_and_echoes_sender(
    running_server, db_session
):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"
    name_c = f"e2e_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, _ = await _register(port, name_a)
    reader_b, writer_b, channel_b, _ = await _register(port, name_b)
    reader_c, writer_c, channel_c, _ = await _register(port, name_c)

    try:
        await send_secure_message(
            writer_a,
            Intent(kind="chat", data={"scope": "private", "target": name_b, "text": "psst"}),
            channel_a,
        )
        heard_by_b = await _next_announce(reader_b, channel_b, "chat")
        assert "psst" in heard_by_b.text
        assert name_a in heard_by_b.text

        sender_echo = await _next_announce(reader_a, channel_a, "chat")
        assert "psst" in sender_echo.text
        assert name_b in sender_echo.text

        try:
            unexpected = await asyncio.wait_for(_next_announce(reader_c, channel_c, "chat"), 0.5)
        except TimeoutError:
            unexpected = None
        assert unexpected is None
    finally:
        for w in (writer_a, writer_b, writer_c):
            w.close()
        for name in (name_a, name_b, name_c):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_private_message_to_unknown_user_gets_chat_error(running_server, db_session):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_a, writer_a, channel_a, _ = await _register(port, name_a)

    try:
        await send_secure_message(
            writer_a,
            Intent(
                kind="chat", data={"scope": "private", "target": "nobody_here", "text": "hi"}
            ),
            channel_a,
        )
        error = await _next_announce(reader_a, channel_a, "chat_error")
        assert "nobody_here" in error.text
    finally:
        writer_a.close()
        player = await PlayerRepo(db_session).get_by_username(name_a)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_online_players_lists_connected_usernames(running_server, db_session):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_a, writer_a, channel_a, _ = await _register(port, name_a)
    _reader_b, writer_b, _channel_b, _ = await _register(port, name_b)

    try:
        await send_secure_message(writer_a, Intent(kind="online_players"), channel_a)
        response = await _next_announce(reader_a, channel_a, "online_players")
        assert response.data["count"] >= 2
        assert name_a in response.data["names"]
        assert name_b in response.data["names"]
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_server_uptime_reports_positive_seconds(running_server, db_session):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_a, writer_a, channel_a, _ = await _register(port, name_a)

    try:
        await send_secure_message(writer_a, Intent(kind="server_uptime"), channel_a)
        response = await _next_announce(reader_a, channel_a, "server_uptime")
        assert response.data["seconds"] >= 0
    finally:
        writer_a.close()
        player = await PlayerRepo(db_session).get_by_username(name_a)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_ping_echoes_back_the_client_timestamp(running_server, db_session):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_a, writer_a, channel_a, _ = await _register(port, name_a)

    try:
        await send_secure_message(
            writer_a, Intent(kind="ping", data={"sent_at": 12345.5}), channel_a
        )
        response = await _next_announce(reader_a, channel_a, "pong")
        assert response.data["sent_at"] == 12345.5
    finally:
        writer_a.close()
        player = await PlayerRepo(db_session).get_by_username(name_a)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()
