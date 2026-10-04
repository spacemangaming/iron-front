"""NetworkThread/authenticate() (client/ui/shell.py) tested against a
real running server -- the wx.Frame parts can't be tested without wx
(not installed on Linux), but the networking bridge has no wx dependency
and is fully real here: a real background thread, a real event loop, a
real TCP connection to a real (in-process) server.
"""
from __future__ import annotations

import asyncio
import uuid

from iron_front.client.ui.shell import NetworkThread, authenticate, map_entry_summary, select_map
from iron_front.common.crypto import read_secure_message, send_secure_message
from iron_front.common.protocol import Announce, Intent
from iron_front.server.db.repo.players import PlayerRepo


async def test_network_thread_runs_coroutines_on_its_own_loop():
    network = NetworkThread()
    network.start()
    try:
        future = network.submit(asyncio.sleep(0.01, result="done"))
        result = await asyncio.wrap_future(future)
        assert result == "done"
    finally:
        network.stop()
        network.join(timeout=2)
        assert not network.is_alive()


def test_map_entry_summary_contains_live_briefing_details():
    summary = map_entry_summary(
        {
            "name": "River Crossing",
            "player_count": 1,
            "style": "Combined arms",
            "width": 320,
            "height": 240,
            "description": "Cross the river.",
            "vehicles": ["Scout Buggy", "Patrol Boat"],
            "domains": ["Ground", "Naval"],
        }
    )
    assert "1 player" in summary
    assert "320 by 240 meters" in summary
    assert "Scout Buggy, Patrol Boat" in summary
    assert "Domains: Ground, Naval" in summary


async def test_authenticate_register_against_real_server(running_server, db_session):
    _, port = running_server
    username = f"e2e_{uuid.uuid4().hex[:12]}"
    network = NetworkThread()
    network.start()
    try:
        future = network.submit(
            authenticate("127.0.0.1", port, "register", username, "pw")
        )
        _reader, writer, _channel, response = await asyncio.wrap_future(future)
        assert isinstance(response, Announce)
        assert response.kind == "map_list"
        assert response.data["maps"]
        welcome = await asyncio.wrap_future(
            network.submit(
                select_map(
                    _reader,
                    writer,
                    _channel,
                    response.data["maps"][0]["id"],
                )
            )
        )
        assert welcome is not None and welcome.kind == "welcome"
        assert "entity_id" in welcome.data
        assert welcome.data["map_id"] == response.data["maps"][0]["id"]

        async def return_to_selector():
            await send_secure_message(writer, Intent(kind="leave_map"), _channel)
            return await read_secure_message(_reader, _channel)

        second_catalog = await asyncio.wrap_future(network.submit(return_to_selector()))
        assert isinstance(second_catalog, Announce)
        assert second_catalog.kind == "map_list"
        assert second_catalog.data["maps"][0]["player_count"] == 0
        writer.close()
    finally:
        network.stop()
        network.join(timeout=2)
        player = await PlayerRepo(db_session).get_by_username(username)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()


async def test_authenticate_wrong_password_returns_auth_error(running_server, db_session):
    _, port = running_server
    username = f"e2e_{uuid.uuid4().hex[:12]}"
    player = await PlayerRepo(db_session).create(username, f"{username}@x.com", "correct")

    network = NetworkThread()
    network.start()
    try:
        future = network.submit(
            authenticate("127.0.0.1", port, "login", username, "wrong")
        )
        _, writer, _channel, response = await asyncio.wrap_future(future)
        assert isinstance(response, Announce)
        assert response.kind == "auth_error"
        writer.close()
    finally:
        network.stop()
        network.join(timeout=2)
        await db_session.delete(player)
        await db_session.commit()
