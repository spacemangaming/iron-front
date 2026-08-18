"""Phase 0 exit test (IMPLEMENTATION_PLAN.md): a scripted client registers,
logs in against Postgres, moves, and receives a msgpack state_delta.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

from iron_front.common.protocol import Announce, Intent, StateDelta, encode, read_message
from iron_front.server.db.repo.players import PlayerRepo


async def _connect(port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection("127.0.0.1", port)


async def test_register_move_receive_state_delta(running_server, db_session):
    _, port = running_server
    username = f"e2e_{uuid.uuid4().hex[:12]}"

    reader, writer = await _connect(port)
    try:
        writer.write(
            encode(
                Intent(
                    kind="register",
                    data={"username": username, "email": f"{username}@x.com", "password": "pw"},
                )
            )
        )
        await writer.drain()

        welcome = await asyncio.wait_for(read_message(reader), timeout=5)
        assert isinstance(welcome, Announce)
        assert welcome.kind == "welcome"
        assert "entity_id" in welcome.data
        start_x = welcome.data["x"]

        writer.write(encode(Intent(kind="move", data={"dx": 1.0, "dy": 0.0})))
        await writer.drain()

        state = await asyncio.wait_for(read_message(reader), timeout=5)
        assert isinstance(state, StateDelta)
        entity_id = welcome.data["entity_id"]
        moved = next(e for e in state.entities if e["id"] == entity_id)
        assert moved["x"] == pytest.approx(start_x + 1.0)

        assert any(
            ev["type"] == "footstep" and ev["entity_id"] == entity_id and ev["tiletype"]
            for ev in state.events
        )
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

    reader, writer = await _connect(port)
    try:
        writer.write(
            encode(Intent(kind="login", data={"username": username, "password": "wrong"}))
        )
        await writer.drain()

        response = await asyncio.wait_for(read_message(reader), timeout=5)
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

    reader, writer = await _connect(port)
    try:
        writer.write(
            encode(
                Intent(
                    kind="register",
                    data={"username": username, "email": "x@x.com", "password": "whatever"},
                )
            )
        )
        await writer.drain()
        first = await asyncio.wait_for(read_message(reader), timeout=5)
        assert isinstance(first, Announce) and first.kind == "auth_error"

        writer.write(
            encode(Intent(kind="login", data={"username": username, "password": "correct"}))
        )
        await writer.drain()
        second = await asyncio.wait_for(read_message(reader), timeout=5)
        assert isinstance(second, Announce) and second.kind == "welcome"
    finally:
        writer.close()
        await db_session.delete(player)
        await db_session.commit()
