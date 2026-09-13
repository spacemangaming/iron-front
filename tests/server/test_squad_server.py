"""Server-side squad wiring (Phase 4.3): intent routing, announcement
targets, chat scoping, and interest tracking of squad mates -- against a
real Server instance with the announce path captured (no sockets, no
Postgres).
"""
from __future__ import annotations

import asyncio

import pytest

from iron_front.common.crypto import send_secure_message
from iron_front.common.protocol import Announce, Intent
from iron_front.server.entity import EntityState
from iron_front.server.main import Server


@pytest.fixture
def server(monkeypatch) -> Server:
    server = Server()
    captured: list[tuple[int, Announce]] = []

    async def fake_send(entity_id: int, announce: Announce) -> None:
        captured.append((entity_id, announce))

    monkeypatch.setattr(server, "_send_announce", fake_send)
    server._captured_announces = captured  # type: ignore[attr-defined]
    return server


def texts_to(entity_id: int, server: Server) -> list[str]:
    return [a.text for target, a in server._captured_announces if target == entity_id]  # type: ignore[attr-defined]


def all_texts(server: Server) -> list[str]:
    return [a.text for _, a in server._captured_announces]  # type: ignore[attr-defined]


async def test_create_then_invite_announces_to_both_sides(server, monkeypatch):
    leader = server.world.spawn(username="alice")
    target = server.world.spawn(username="bob")

    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "Bravo Six"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))

    assert "Squad 'Bravo Six' created. Invite players with /sq invite name." in texts_to(leader.entity_id, server)
    invite = next(t for t in texts_to(target.entity_id, server) if "invites you" in t)
    assert "Bravo Six" in invite and "Y to accept" in invite


async def test_accept_joins_and_tells_the_squad(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "Bravo Six"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))

    assert "You joined squad 'Bravo Six'." in texts_to(member.entity_id, server)
    assert "bob joined the squad." in texts_to(leader.entity_id, server)


async def test_decline_tells_the_leader_who(server):
    leader = server.world.spawn(username="alice")
    invitee = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(invitee.entity_id, Intent(kind="squad", data={"action": "decline"}))
    assert "Invitation declined." in texts_to(invitee.entity_id, server)
    assert "bob declined your invite." in texts_to(leader.entity_id, server)


async def test_squad_chat_reaches_members_only(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    outsider = server.world.spawn(username="eve")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_chat(
        leader.entity_id, Intent(kind="chat", data={"scope": "squad", "text": "push north"})
    )

    squad_lines_to_member = [t for t in texts_to(member.entity_id, server) if "push north" in t]
    squad_lines_to_outsider = [t for t in texts_to(outsider.entity_id, server) if "push north" in t]
    assert squad_lines_to_member == ["Squad alice: push north"]
    assert squad_lines_to_outsider == []


async def test_squad_chat_without_a_squad_is_a_spoken_refusal(server):
    loner = server.world.spawn(username="eve")
    await server._handle_chat(loner.entity_id, Intent(kind="chat", data={"scope": "squad", "text": "hi"}))
    assert "You are not in a squad." in all_texts(server)


async def test_squad_status_speaks_clock_and_distance(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    leader.x, leader.y, leader.facing = 10.0, 10.0, 0.0  # facing north
    member.x, member.y = 10.0, 30.0  # dead north: 12 o'clock, ~20 meters
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "status"}))

    status = next(t for t in texts_to(leader.entity_id, server) if t.startswith("Squad S:"))
    assert "bob, 12 o'clock, 20 meters" in status


async def test_squad_status_says_down_for_dead_members(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    member.state = EntityState.DEAD
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "status"}))
    assert "bob, down" in texts_to(leader.entity_id, server)[0]


async def test_squad_status_alone_says_just_you(server):
    loner = server.world.spawn(username="eve")
    await server._handle_squad(loner.entity_id, Intent(kind="squad", data={"action": "create", "name": "Solo"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]
    await server._handle_squad(loner.entity_id, Intent(kind="squad", data={"action": "status"}))
    assert "Squad Solo: just you." in texts_to(loner.entity_id, server)


async def test_leave_announces_to_the_remaining_members(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "leave"}))
    assert "You left squad 'S'." in texts_to(member.entity_id, server)
    assert "bob left the squad." in texts_to(leader.entity_id, server)


async def test_leader_leaving_transfers_leadership_with_announcements(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "leave"}))
    assert "alice left the squad." in texts_to(member.entity_id, server)
    assert "You are now the squad leader." in texts_to(member.entity_id, server)
    assert server.squads.squad_of(member.entity_id).leader_id == member.entity_id  # type: ignore[union-attr]


async def test_kick_tells_the_kicked_and_the_squad(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    watcher = server.world.spawn(username="carol")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    for name in ("bob", "carol"):
        await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": name}))
        await server._handle_squad(
            member.entity_id if name == "bob" else watcher.entity_id,
            Intent(kind="squad", data={"action": "accept"}),
        )
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "kick", "target": "bob"}))
    assert "You were removed from squad 'S'." in texts_to(member.entity_id, server)
    assert "bob was removed from the squad." in texts_to(watcher.entity_id, server)


async def test_disband_tells_every_member(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "disband"}))
    assert "Squad 'S' has been disbanded." in texts_to(member.entity_id, server)
    assert server.squads.squad_of(leader.entity_id) is None


async def test_errors_are_spoken_to_the_actor(server):
    loner = server.world.spawn(username="eve")
    await server._handle_squad(loner.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    assert "You are not in a squad." in texts_to(loner.entity_id, server)


async def test_disconnect_removes_the_player_from_the_roster(server):
    leader = server.world.spawn(username="alice")
    member = server.world.spawn(username="bob")
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))
    server._captured_announces.clear()  # type: ignore[attr-defined]

    departure = server.squads.remove_player(member.entity_id)
    assert departure is not None
    await server._announce_departure(departure)
    assert "bob disconnected." in texts_to(leader.entity_id, server)


async def test_squad_mates_are_tracked_beyond_interest_radius(server):
    """README §4's "explicitly tracked" exception: the StateDelta carries
    squad mates at any range (the status hotkey needs their position),
    while strangers outside the radius stay culled."""
    server_obj = server
    leader = server_obj.world.spawn(username="alice")
    member = server_obj.world.spawn(username="bob")
    stranger = server_obj.world.spawn(username="eve")
    await server_obj._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "create", "name": "S"}))
    await server_obj._handle_squad(leader.entity_id, Intent(kind="squad", data={"action": "invite", "target": "bob"}))
    await server_obj._handle_squad(member.entity_id, Intent(kind="squad", data={"action": "accept"}))

    # Scatter everyone far beyond the 30-unit interest radius.
    leader.x, leader.y = 0.0, 0.0
    member.x, member.y = 500.0, 500.0
    stranger.x, stranger.y = 0.0, 200.0

    server_obj.interest.rebuild(server_obj.world.entities.values())
    visible_ids = {e.entity_id for e in server_obj._visible_entities(leader)}
    assert member.entity_id in visible_ids  # tracked despite distance
    assert stranger.entity_id not in visible_ids  # still culled


# --- over-the-wire (Postgres-gated, like the other e2e paths) ----------------


async def test_squad_invite_accept_and_chat_over_the_wire(running_server, db_session):
    """Real clients over the socket: alice creates and invites, bob accepts,
    squad chat reaches alice + bob but not stranger charlie."""
    import uuid

    from iron_front.common.crypto import read_secure_message
    from iron_front.common.protocol import StateDelta
    from tests.server.test_end_to_end import _register

    async def drain_messages(reader, channel, duration):
        loop = asyncio.get_event_loop()
        deadline = loop.time() + duration
        out = []
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return out
            try:
                message = await asyncio.wait_for(
                    read_secure_message(reader, channel), timeout=remaining
                )
            except TimeoutError:
                return out
            if message is not None:
                out.append(message)

    async def drain_announces(reader, channel, duration=0.4):
        return [
            m.text
            for m in await drain_messages(reader, channel, duration)
            if not isinstance(m, StateDelta) and getattr(m, "text", "")
        ]

    _server_obj, port = running_server
    name_a, name_b, name_c = (f"sq_{uuid.uuid4().hex[:8]}" for _ in range(3))
    reader_a, writer_a, channel_a, _w = await _register(port, name_a)
    reader_b, writer_b, channel_b, _w = await _register(port, name_b)
    reader_c, writer_c, channel_c, _w = await _register(port, name_c)

    try:
        # Drain the welcome bursts so later reads see only squad traffic.
        await drain_messages(reader_a, channel_a, 0.3)
        await drain_messages(reader_b, channel_b, 0.3)
        await drain_messages(reader_c, channel_c, 0.3)

        await send_secure_message(
            writer_a,
            Intent(kind="squad", data={"action": "create", "name": "Wire Squad"}),
            channel_a,
        )
        await drain_messages(reader_a, channel_a, 0.3)
        await send_secure_message(
            writer_a, Intent(kind="squad", data={"action": "invite", "target": name_b}), channel_a
        )
        invite_texts = await drain_announces(reader_b, channel_b)
        invite = next(t for t in invite_texts if "invites you to join squad" in t)
        assert "Wire Squad" in invite and "Y to accept" in invite

        await send_secure_message(
            writer_b, Intent(kind="squad", data={"action": "accept"}), channel_b
        )
        joined = await drain_announces(reader_b, channel_b)
        assert any("You joined squad 'Wire Squad'." in t for t in joined)

        await drain_messages(reader_a, channel_a, 0.2)
        await send_secure_message(
            writer_b,
            Intent(kind="chat", data={"scope": "squad", "text": "moving up"}),
            channel_b,
        )
        heard_a = await drain_announces(reader_a, channel_a)
        heard_c = await drain_announces(reader_c, channel_c)
        assert any("moving up" in t for t in heard_a)
        assert not any("moving up" in t for t in heard_c)
    finally:
        for writer in (writer_a, writer_b, writer_c):
            writer.close()


# --- chat hygiene (Phase 4.6, ported from ZHA's chattimer + length cap) ----------


async def test_chat_flood_is_rate_limited(server):
    alice = server.world.spawn(username="alice")
    await server._handle_chat(alice.entity_id, Intent(kind="chat", data={"scope": "global", "text": "one"}))
    await server._handle_chat(alice.entity_id, Intent(kind="chat", data={"scope": "global", "text": "two"}))
    errors = [t for t in texts_to(alice.entity_id, server) if "Wait one second" in t]
    assert len(errors) == 1
    # the first message went out
    assert any(t.endswith("alice: one") for t in texts_to(alice.entity_id, server))


async def test_oversized_chat_is_refused(server):
    alice = server.world.spawn(username="alice")
    await server._handle_chat(
        alice.entity_id, Intent(kind="chat", data={"scope": "global", "text": "x" * 301})
    )
    assert any("Message too long" in t for t in texts_to(alice.entity_id, server))


async def test_rate_limit_does_not_carry_across_players(server):
    alice = server.world.spawn(username="alice")
    bob = server.world.spawn(username="bob")
    await server._handle_chat(alice.entity_id, Intent(kind="chat", data={"scope": "global", "text": "hi"}))
    await server._handle_chat(bob.entity_id, Intent(kind="chat", data={"scope": "global", "text": "hi"}))
    assert not any("Wait one second" in t for t in texts_to(bob.entity_id, server))
