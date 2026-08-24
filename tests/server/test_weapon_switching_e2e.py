"""Weapon switching (Phase 2.3 follow-up): without this, the content
registry's roster (server/content/loader.py, Phase 2.1) is unreachable
in play -- every player spawns hardcoded to one weapon with no way to
equip another. Checked over the real network path like the other e2e
suites, using two real content weapons whose ranges differ enough to
prove a switch actually changed which config is authoritative.
"""
from __future__ import annotations

import asyncio
import uuid

from iron_front.common.crypto import send_secure_message
from iron_front.common.protocol import Intent
from iron_front.server.db.repo.players import PlayerRepo
from tests.server.test_chat_e2e import _next_announce
from tests.server.test_combat_e2e import _drain_events
from tests.server.test_end_to_end import _register


async def test_switch_weapon_changes_effective_range(running_server, db_session):
    server_obj, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    name_b = f"e2e_{uuid.uuid4().hex[:12]}"

    reader_a, writer_a, channel_a, welcome_a = await _register(port, name_a)
    _reader_b, writer_b, _channel_b, welcome_b = await _register(port, name_b)
    id_a, id_b = welcome_a.data["entity_id"], welcome_b.data["entity_id"]

    try:
        entity_a = server_obj.world.entities[id_a]
        entity_b = server_obj.world.entities[id_b]
        # 10 units: within grenner_p9's 40-unit range, well beyond
        # falken_combat_knife's 2.5-unit range.
        entity_b.x, entity_b.y = entity_a.x, entity_a.y + 10.0
        entity_a.facing = 0.0

        await send_secure_message(writer_a, Intent(kind="fire"), channel_a)
        events = await _drain_events(reader_a, channel_a, duration=0.4)
        assert any(ev["type"] == "damage" and ev["entity_id"] == id_b for ev in events), (
            "default weapon (grenner_p9) should reach a target 10 units away"
        )

        await send_secure_message(
            writer_a,
            Intent(kind="switch_weapon", data={"weapon_id": "falken_combat_knife"}),
            channel_a,
        )
        # switch_weapon resets cooldown, but the fresh WeaponState still
        # has to clear its own fire_interval before it'll fire again.
        await asyncio.sleep(0.8)
        await send_secure_message(writer_a, Intent(kind="fire"), channel_a)
        events = await _drain_events(reader_a, channel_a, duration=0.4)
        assert not any(ev["type"] == "damage" and ev["entity_id"] == id_b for ev in events), (
            "combat knife's 2.5-unit range should not reach a target 10 units away"
        )
    finally:
        writer_a.close()
        writer_b.close()
        for name in (name_a, name_b):
            player = await PlayerRepo(db_session).get_by_username(name)
            if player is not None:
                await db_session.delete(player)
        await db_session.commit()


async def test_switch_weapon_to_unknown_id_is_silently_ignored(running_server, db_session):
    _, port = running_server
    name_a = f"e2e_{uuid.uuid4().hex[:12]}"
    reader_a, writer_a, channel_a, _ = await _register(port, name_a)

    try:
        await send_secure_message(
            writer_a,
            Intent(kind="switch_weapon", data={"weapon_id": "not_a_real_weapon"}),
            channel_a,
        )
        # No crash -- just confirm the connection is still alive and
        # processing by round-tripping a status query.
        await send_secure_message(writer_a, Intent(kind="server_uptime"), channel_a)
        response = await _next_announce(reader_a, channel_a, "server_uptime")
        assert response.data["seconds"] >= 0
    finally:
        writer_a.close()
        player = await PlayerRepo(db_session).get_by_username(name_a)
        if player is not None:
            await db_session.delete(player)
            await db_session.commit()
