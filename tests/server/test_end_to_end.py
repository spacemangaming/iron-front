"""Phase 0 exit test (IMPLEMENTATION_PLAN.md): a scripted client registers,
logs in against Postgres, moves, and receives a msgpack state_delta.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from iron_front.common.crypto import (
    SecureChannel,
    generate_keypair,
    perform_client_handshake,
    read_secure_message,
    send_secure_message,
)
from iron_front.common.protocol import Announce, Intent, StateDelta
from iron_front.server.db.repo.players import PlayerRepo


async def _connect(
    port: int,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, SecureChannel]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    channel = await perform_client_handshake(reader, writer, generate_keypair())
    return reader, writer, channel


async def _register(port: int, username: str) -> tuple[
    asyncio.StreamReader, asyncio.StreamWriter, SecureChannel, Announce
]:
    reader, writer, channel = await _connect(port)
    await send_secure_message(
        writer,
        Intent(
            kind="register",
            data={"username": username, "email": f"{username}@x.com", "password": "pw"},
        ),
        channel,
    )
    welcome = await _select_first_map(reader, writer, channel)
    assert isinstance(welcome, Announce) and welcome.kind == "welcome"
    return reader, writer, channel, welcome


async def _select_first_map(reader, writer, channel) -> Announce:
    catalog = await asyncio.wait_for(read_secure_message(reader, channel), timeout=5)
    assert isinstance(catalog, Announce) and catalog.kind == "map_list"
    maps = catalog.data["maps"]
    assert maps
    await send_secure_message(
        writer,
        Intent(kind="select_map", data={"map_id": maps[0]["id"]}),
        channel,
    )
    welcome = await asyncio.wait_for(read_secure_message(reader, channel), timeout=5)
    assert isinstance(welcome, Announce)
    return welcome


async def test_register_move_receive_state_delta(running_server, db_session):
    _, port = running_server
    username = f"e2e_{uuid.uuid4().hex[:12]}"

    reader, writer, channel = await _connect(port)
    try:
        await send_secure_message(
            writer,
            Intent(
                kind="register",
                data={"username": username, "email": f"{username}@x.com", "password": "pw"},
            ),
            channel,
        )

        welcome = await _select_first_map(reader, writer, channel)
        assert isinstance(welcome, Announce)
        assert welcome.kind == "welcome"
        assert "entity_id" in welcome.data
        start_x = welcome.data["x"]
        entity_id = welcome.data["entity_id"]

        # Two moves under MAX_MOVE_PER_TICK (2.0), spaced past a tick
        # interval so the anti-cheat move budget resets between them.
        await send_secure_message(
            writer, Intent(kind="move", data={"dx": 1.2, "dy": 0.0}), channel
        )
        await asyncio.sleep(0.1)
        await send_secure_message(
            writer, Intent(kind="move", data={"dx": 1.2, "dy": 0.0}), channel
        )

        loop = asyncio.get_event_loop()
        deadline = loop.time() + 1.0
        last_x = None
        saw_footstep = False
        while loop.time() < deadline:
            try:
                state = await asyncio.wait_for(
                    read_secure_message(reader, channel), timeout=deadline - loop.time()
                )
            except TimeoutError:
                break
            assert isinstance(state, StateDelta)
            moved = next((e for e in state.entities if e["id"] == entity_id), None)
            if moved is not None:
                last_x = moved["x"]
            if any(
                ev["type"] == "footstep" and ev["entity_id"] == entity_id and ev["tiletype"]
                for ev in state.events
            ):
                saw_footstep = True
            if last_x is not None and last_x == pytest.approx(start_x + 2.4):
                break

        assert last_x == pytest.approx(start_x + 2.4)
        assert saw_footstep
    finally:
        writer.close()
        # confirm the player actually landed in Postgres, not just in-memory
        # -- in a finally so a failed assertion above doesn't leak the row
        player = await PlayerRepo(db_session).get_by_username(username)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()
    assert player is not None


async def test_login_with_wrong_password_gets_auth_error(running_server, db_session):
    _, port = running_server
    username = f"e2e_{uuid.uuid4().hex[:12]}"
    player = await PlayerRepo(db_session).create(username, f"{username}@x.com", "correct")

    reader, writer, channel = await _connect(port)
    try:
        await send_secure_message(
            writer, Intent(kind="login", data={"username": username, "password": "wrong"}), channel
        )

        response = await asyncio.wait_for(read_secure_message(reader, channel), timeout=5)
        assert isinstance(response, Announce)
        assert response.kind == "auth_error"
    finally:
        writer.close()
        await db_session.delete(player)
        await db_session.commit()


async def test_duplicate_registration_gets_auth_error_then_can_retry_login(
    running_server, db_session
):
    _, port = running_server
    username = f"e2e_{uuid.uuid4().hex[:12]}"
    player = await PlayerRepo(db_session).create(username, f"{username}@x.com", "correct")

    reader, writer, channel = await _connect(port)
    try:
        await send_secure_message(
            writer,
            Intent(
                kind="register",
                data={"username": username, "email": "x@x.com", "password": "whatever"},
            ),
            channel,
        )
        first = await asyncio.wait_for(read_secure_message(reader, channel), timeout=5)
        assert isinstance(first, Announce) and first.kind == "auth_error"

        await send_secure_message(
            writer, Intent(kind="login", data={"username": username, "password": "correct"}), channel
        )
        catalog = await asyncio.wait_for(read_secure_message(reader, channel), timeout=5)
        assert isinstance(catalog, Announce) and catalog.kind == "map_list"
        await send_secure_message(
            writer,
            Intent(kind="select_map", data={"map_id": catalog.data["maps"][0]["id"]}),
            channel,
        )
        second = await asyncio.wait_for(read_secure_message(reader, channel), timeout=5)
        assert isinstance(second, Announce) and second.kind == "welcome"
    finally:
        writer.close()
        await db_session.delete(player)
        await db_session.commit()


async def test_interest_management_filters_and_updates_over_the_wire(running_server, db_session):
    """Phase 1.4 exit behavior, checked over the real network path (not
    just InterestGrid in isolation): two clients spawn far apart (the map's
    two spawn points are 50 units apart, past INTEREST_RADIUS=30) and don't
    see each other; once one is moved within range, both do."""
    server_obj, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, welcome_a = await _register(port, name_a)
    reader_b, writer_b, channel_b, welcome_b = await _register(port, name_b)
    id_a, id_b = welcome_a.data["entity_id"], welcome_b.data["entity_id"]

    try:
        state_a = await asyncio.wait_for(read_secure_message(reader_a, channel_a), timeout=5)
        assert isinstance(state_a, StateDelta)
        assert {e["id"] for e in state_a.entities} == {id_a}  # b is out of range

        # Reach into the running server and reposition b next to a --
        # simulating "b walked over" without needing dozens of move ticks.
        entity_a = server_obj.world.entities[id_a]
        entity_b = server_obj.world.entities[id_b]
        entity_b.x, entity_b.y = entity_a.x + 5.0, entity_a.y

        state_a2 = await asyncio.wait_for(read_secure_message(reader_a, channel_a), timeout=5)
        state_b2 = await asyncio.wait_for(read_secure_message(reader_b, channel_b), timeout=5)
        # Phase 3.5's per-viewer change tracking only sends entities that
        # actually changed for that viewer -- a hasn't moved, so a's own
        # (unchanged) entity is legitimately omitted from its own delta
        # here, only the newly-visible b goes out. The thing this test
        # actually cares about (mutual visibility once in range) is that
        # each side's newly-visible neighbor shows up, not that every
        # delta restates everything either side already knew.
        assert id_b in {e["id"] for e in state_a2.entities}
        assert id_a in {e["id"] for e in state_b2.entities}
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()
