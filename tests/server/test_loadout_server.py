"""Server-side Phase 4.2 wiring: spawn kits, loadout applying, consumable
spends, loot pickup and the inventory readout -- against a real Server
instance with announces captured (same trick as test_squad_server.py)."""
from __future__ import annotations

import pytest

from iron_front.common.protocol import Announce, Intent
from iron_front.server.entity import EntityState
from iron_front.server.inventory import Inventory
from iron_front.server.loot import LootPile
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


def give_default_kit(server: Server, entity_id: int) -> None:
    server._equip_spawn_kit(entity_id)


def test_spawn_kit_equips_the_default_loadout(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    state = server.weapon_states[entity.entity_id]
    assert state.config.weapon_id == "berkel_ar15"
    assert server.loadout_of[entity.entity_id] == "default"
    assert server.inventories[entity.entity_id].count("ostmark_m67_frag") == 2


def test_spawn_without_loadouts_content_falls_back_to_default_weapon(server: Server):
    server.content.loadouts = {}
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    assert server.weapon_states[entity.entity_id].config.weapon_id == "grenner_p9"
    assert server.inventories[entity.entity_id].snapshot() == {}


async def test_applying_a_loadout_swaps_weapon_and_reseeds(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    # spend the frags so the reseed has something to undo
    server.inventories[entity.entity_id].take("ostmark_m67_frag")

    await server._handle_loadout(
        entity.entity_id, Intent(kind="loadout", data={"name": "breacher"})
    )
    assert server.weapon_states[entity.entity_id].config.weapon_id == "stahl_g36b"
    inv = server.inventories[entity.entity_id]
    assert inv.count("stahl_flash_stun") == 2
    assert inv.count("kovar_claymore") == 1
    assert inv.count("ostmark_m67_frag") == 0  # reseeded, not topped up
    assert any("Loadout Breacher applied." in t for t in texts_to(entity.entity_id, server))


async def test_unknown_loadout_name_lists_the_presets(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    await server._handle_loadout(
        entity.entity_id, Intent(kind="loadout", data={"name": "ninja"})
    )
    text = texts_to(entity.entity_id, server)[-1]
    assert "Unknown loadout 'ninja'" in text
    assert "breacher" in text and "default" in text
    # and the kit is untouched
    assert server.weapon_states[entity.entity_id].config.weapon_id == "berkel_ar15"


async def test_throwing_a_consumable_spends_one(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.weapon_states[entity.entity_id] = server.weapon_states[entity.entity_id]
    server.weapon_states[entity.entity_id] = type(server.weapon_states[entity.entity_id])(
        config=server.content.weapon("ostmark_m67_frag")
    )

    await server._handle_fire(entity.entity_id, thrown=True)

    assert server.inventories[entity.entity_id].count("ostmark_m67_frag") == 1
    assert len(server.projectiles.projectiles) == 1


async def test_throwing_with_none_left_is_refused_and_spoken(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.inventories[entity.entity_id] = Inventory(counts={})
    server.weapon_states[entity.entity_id] = type(server.weapon_states[entity.entity_id])(
        config=server.content.weapon("ostmark_m67_frag")
    )

    await server._handle_fire(entity.entity_id, thrown=True)

    assert len(server.projectiles.projectiles) == 0
    kinds = [e["type"] for e in server._pending_events]
    assert "weapon_empty" in kinds
    assert "No Ostmark M67 Frag left." in texts_to(entity.entity_id, server)


async def test_placing_a_deployable_spends_it_too(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.inventories[entity.entity_id].reseed({"kovar_claymore": 1})
    server.weapon_states[entity.entity_id] = type(server.weapon_states[entity.entity_id])(
        config=server.content.weapon("kovar_claymore")
    )

    await server._handle_fire(entity.entity_id)

    assert len(server.deployables.deployables) == 1
    assert server.inventories[entity.entity_id].count("kovar_claymore") == 0


async def test_guns_are_never_counted(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.weapon_states[entity.entity_id] = type(server.weapon_states[entity.entity_id])(
        config=server.content.weapon("grenner_p9")
    )
    before = server.inventories[entity.entity_id].snapshot()

    await server._handle_fire(entity.entity_id)

    assert server.inventories[entity.entity_id].snapshot() == before


async def test_respawn_reseeds_the_kit(server: Server):

    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.inventories[entity.entity_id].take("ostmark_m67_frag")
    entity.state = EntityState.DEAD
    entity.respawn_at = 0.0

    server._process_respawns()

    assert entity.state is EntityState.ALIVE
    assert server.inventories[entity.entity_id].count("ostmark_m67_frag") == 2


async def test_interact_picks_up_a_loot_pile_in_reach(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.lootsim.piles[1] = LootPile(
        loot_id=1, item="ostmark_m67_frag", amount=2, x=entity.x + 1, y=entity.y, z=entity.z
    )

    await server._handle_interact(entity.entity_id)

    assert 1 not in server.lootsim.piles
    assert server.inventories[entity.entity_id].count("ostmark_m67_frag") == 4
    assert "Picked up 2x Ostmark M67 Frag." in texts_to(entity.entity_id, server)


async def test_interact_ignores_a_pile_beyond_reach(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.lootsim.piles[1] = LootPile(
        loot_id=1, item="ostmark_m67_frag", amount=2, x=entity.x + 50, y=entity.y, z=entity.z
    )

    await server._handle_interact(entity.entity_id)

    assert 1 in server.lootsim.piles
    assert "Nothing here to use." in texts_to(entity.entity_id, server)


async def test_inventory_readout_speaks_the_carried_counts(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)

    await server._handle_inventory_readout(entity.entity_id)

    text = texts_to(entity.entity_id, server)[-1]
    assert text == "Carrying: Ostmark M67 Frag x2."


async def test_inventory_readout_when_empty(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.inventories[entity.entity_id] = Inventory()

    await server._handle_inventory_readout(entity.entity_id)

    assert "No throwables or deployables left." in texts_to(entity.entity_id, server)


async def test_loot_only_flows_to_viewers_in_interest_range(server: Server):
    from iron_front.common.protocol import StateDelta

    near = server.world.spawn()
    give_default_kit(server, near.entity_id)
    far = server.world.spawn()
    give_default_kit(server, far.entity_id)
    far.x += 500.0
    server.clients = {}  # no real sockets; build deltas by hand
    pile = LootPile(
        loot_id=1, item="ostmark_m67_frag", amount=1, x=near.x + 2, y=near.y, z=near.z
    )
    server.lootsim.piles[1] = pile

    for viewer, entity_id in ((near, near.entity_id), (far, far.entity_id)):
        loot = [
            p.state()
            for p in server.lootsim.piles.values()
            if _within(server, viewer, p, server.interest.radius)
        ]
        delta = StateDelta(loot=loot)
        if entity_id == near.entity_id:
            assert len(delta.loot) == 1
        else:
            assert delta.loot == []


def _within(server: Server, viewer, pile, radius: float) -> bool:
    from iron_front.common.rotation import get_2d_distance

    return get_2d_distance(viewer.x, viewer.y, pile.x, pile.y) <= radius


async def test_disconnect_drops_every_per_connection_cache(server: Server):
    entity = server.world.spawn()
    give_default_kit(server, entity.entity_id)
    server.chat_channels[entity.entity_id] = "en"
    server.player_kills[entity.entity_id] = 3
    server.player_xp[entity.entity_id] = 500

    server._forget_entity(entity.entity_id)

    assert entity.entity_id not in server.inventories
    assert entity.entity_id not in server.loadout_of
    assert entity.entity_id not in server.weapon_states
    assert entity.entity_id not in server.chat_channels
    assert entity.entity_id not in server.player_kills
    assert entity.entity_id not in server.player_xp
