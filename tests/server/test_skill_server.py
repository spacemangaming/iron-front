"""Server-side skill wiring (Phase 4.4): buy/use/list, rank gating, and
the four effect hooks -- against a real Server with announces captured."""
from __future__ import annotations

import time

import pytest

from iron_front.common.protocol import Announce, Intent
from iron_front.server.combat.weapon import WeaponState
from iron_front.server.entity import EntityState
from iron_front.server.main import Server
from iron_front.server.skills import SkillSet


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


def last_announce(entity_id: int, server: Server) -> Announce:
    matches = [a for target, a in server._captured_announces if target == entity_id]  # type: ignore[attr-defined]
    return matches[-1]


def seeded(server: Server, entity_id: int, xp: int = 0, levels: dict | None = None) -> None:
    import uuid as uuid_mod

    server.player_xp[entity_id] = xp
    server.skill_sets[entity_id] = SkillSet(levels=levels or {})
    entity = server.world.entities.get(entity_id)
    if entity is not None and entity.player_id is None:
        entity.player_id = str(uuid_mod.uuid4())
    # Purchases are refused without durable persistence, so the wiring
    # tests stand in for Postgres with a recording fake (the real path is
    # covered by the Postgres-gated repo tests).
    server._persisted: list[tuple[str, int]] = []  # type: ignore[attr-defined]

    async def fake_persist(player_id: str, skill_id: str, level: int) -> bool:
        server._persisted.append((skill_id, level))  # type: ignore[attr-defined]
        return True

    server._persist_skill_level = fake_persist  # type: ignore[method-assign]


async def test_buy_succeeds_with_points_and_rank(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=3000)  # 6 points, rank Sergeant

    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "buy", "name": "quick_reload"})
    )

    set_ = server.skill_sets[entity.entity_id]
    assert set_.level("quick_reload") == 1
    assert ("quick_reload", 1) in server._persisted  # type: ignore[attr-defined]
    assert "is now level 1 of 3" in texts_to(entity.entity_id, server)[-1]
    assert "4 skill points left" in texts_to(entity.entity_id, server)[-1]


async def test_buy_refuses_without_points(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=600)  # rank Private (gate passed), 1 point

    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "buy", "name": "quick_reload"})
    )

    assert server.skill_sets[entity.entity_id].level("quick_reload") == 0
    assert "Not enough skill points" in texts_to(entity.entity_id, server)[-1]
    assert "need 2, have 1" in texts_to(entity.entity_id, server)[-1]


async def test_buy_refuses_below_the_rank_gate(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=1500)  # Private: 3 points, rank below Sergeant

    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "buy", "name": "sprint_burst"})
    )

    assert "unlocks at rank Sergeant" in texts_to(entity.entity_id, server)[-1]
    assert server.skill_sets[entity.entity_id].level("sprint_burst") == 0


async def test_buy_refuses_when_mastered(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=3000, levels={"quick_reload": 3})

    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "buy", "name": "quick_reload"})
    )

    assert "fully mastered" in texts_to(entity.entity_id, server)[-1]


async def test_unknown_skill_name_is_spoken(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id)
    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "buy", "name": "cloak"})
    )
    assert "Unknown skill 'cloak'" in texts_to(entity.entity_id, server)[-1]


async def test_list_sends_the_menu_snapshot(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=1500, levels={"quick_reload": 1})

    await server._handle_skill(entity.entity_id, Intent(kind="skill", data={"action": "list"}))

    announce = last_announce(entity.entity_id, server)
    assert announce.kind == "skills"
    assert announce.data["points"] == 3 - 2
    entry = next(e for e in announce.data["skills"] if e["id"] == "quick_reload")
    assert entry["level"] == 1 and entry["next_cost"] == 3
    assert entry["description"]


async def test_use_activates_an_owned_active_skill(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=6000, levels={"sprint_burst": 1})

    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "use", "name": "sprint_burst"})
    )

    assert "Sprint Burst active." in texts_to(entity.entity_id, server)
    set_ = server.skill_sets[entity.entity_id]
    assert set_.cooldown_until["sprint_burst"] > time.monotonic()


async def test_use_respects_the_cooldown(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=6000, levels={"sprint_burst": 1})
    now = time.monotonic()
    server.skill_sets[entity.entity_id].cooldown_until["sprint_burst"] = now + 42.0

    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "use", "name": "sprint_burst"})
    )

    text = texts_to(entity.entity_id, server)[-1]
    assert "cooling down" in text and "42 seconds left" in text


async def test_use_refuses_a_passive_skill(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=3000, levels={"quick_reload": 1})
    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "use", "name": "quick_reload"})
    )
    assert "passive" in texts_to(entity.entity_id, server)[-1]


async def test_use_refuses_an_unowned_active(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, xp=6000)
    await server._handle_skill(
        entity.entity_id, Intent(kind="skill", data={"action": "use", "name": "sprint_burst"})
    )
    assert "don't own" in texts_to(entity.entity_id, server)[-1]


async def test_spread_skill_tightens_the_hitscan_cone(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, levels={"steady_aim": 3})
    import pytest as _pytest

    assert server._skill_multiplier(entity.entity_id, "spread") == _pytest.approx(0.7)
    # and the fire path applies it without crashing:
    server.weapon_states[entity.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    entity.state = EntityState.ALIVE
    await server._handle_fire(entity.entity_id)


async def test_reload_skill_shortens_the_timer(server: Server):
    entity = server.world.spawn()
    entity.state = EntityState.ALIVE
    seeded(server, entity.entity_id, levels={"quick_reload": 2})
    config = server.content.weapon("grenner_p9")
    server.weapon_states[entity.entity_id] = WeaponState(config=config)

    server._handle_reload(entity.entity_id)  # sync: nothing to await in it

    state = server.weapon_states[entity.entity_id]
    assert state.reloading
    remaining = state.reload_ends_at - time.monotonic()
    assert remaining < config.reload_time / 1000.0  # 1.8s -> 1.26s


async def test_sprint_burst_widens_only_the_sprint_budget(server: Server):

    entity = server.world.spawn()
    entity.state = EntityState.ALIVE
    seeded(server, entity.entity_id, levels={"sprint_endurance": 3, "sprint_burst": 1})
    server.skill_sets[entity.entity_id].active_until["sprint_burst"] = time.monotonic() + 10.0
    # 1.0 + 0.1*3 passive + 0.5 active = 1.8 (the burst only counts while owned AND open)
    mult = server._skill_multiplier(entity.entity_id, "sprint")
    import pytest as _pytest

    assert mult == _pytest.approx(1.8)

    result = server.world.apply_move(
        entity.entity_id, 2.0, 0.0, sprint=True, sprint_budget_multiplier=mult
    )
    assert result.moved


async def test_walk_budget_is_never_widened(server: Server):
    entity = server.world.spawn()
    entity.state = EntityState.ALIVE
    result = server.world.apply_move(
        entity.entity_id, 5.0, 0.0, sprint=False, sprint_budget_multiplier=3.0
    )
    assert not result.moved  # 5 > MAX_MOVE_PER_TICK regardless of multiplier
    assert result.rate_limited


async def test_grenade_knowledge_adds_to_the_spawn_kit(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, levels={"grenade_knowledge": 2})
    server._equip_spawn_kit(entity.entity_id)
    # default kit seeds 2 frags; +2 levels of +1
    assert server.inventories[entity.entity_id].count("ostmark_m67_frag") == 4
    # deployables are not throwables -- claymore seeds stay as authored
    assert server.inventories[entity.entity_id].count("kovar_claymore") == 0


async def test_skill_error_announced_for_unknown_skill_when_tree_off(server: Server):
    server.content.skills = None
    entity = server.world.spawn()
    await server._handle_skill(entity.entity_id, Intent(kind="skill", data={"action": "list"}))
    assert "no skill tree" in texts_to(entity.entity_id, server)[-1]


async def test_disconnect_drops_the_skill_cache(server: Server):
    entity = server.world.spawn()
    seeded(server, entity.entity_id, levels={"quick_reload": 1})
    server._forget_entity(entity.entity_id)
    assert entity.entity_id not in server.skill_sets
