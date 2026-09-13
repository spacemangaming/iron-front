"""Attachment content validation + server wiring (Phase 4.5)."""
from __future__ import annotations

import uuid

import pytest

from iron_front.common.protocol import Announce, Intent
from iron_front.server.combat.weapon import WeaponState
from iron_front.server.content.loader import (
    ContentError,
    ContentRegistry,
    validate_attachments_data,
)
from iron_front.server.main import Server
from iron_front.server.skills import points_available


def good_spec() -> dict:
    return {
        "attachments": {
            "suppressor": {
                "display_name": "Suppressor",
                "categories": ["primary", "secondary"],
                "cost": 3,
                "effects": {"silenced": True},
            }
        }
    }


# --- content validation ---------------------------------------------------------


def test_valid_spec_passes():
    assert validate_attachments_data(good_spec(), {}) == []


def test_unknown_effect_rejected():
    data = good_spec()
    data["attachments"]["suppressor"]["effects"]["camo"] = True
    assert any("unknown effect 'camo'" in e for e in validate_attachments_data(data, {}))


def test_costs_must_be_positive_ints():
    data = good_spec()
    data["attachments"]["suppressor"]["cost"] = 0
    assert any("'cost' must be a positive int" in e for e in validate_attachments_data(data, {}))


def test_weapon_allowlist_cross_checks_the_roster():
    data = good_spec()
    data["attachments"]["suppressor"]["weapons"] = ["berkel_x99"]
    assert any("unknown weapon 'berkel_x99'" in e for e in validate_attachments_data(data, {}))


def test_categories_must_be_known():
    data = good_spec()
    data["attachments"]["suppressor"]["categories"] = ["sidearm"]
    assert any("unknown category 'sidearm'" in e for e in validate_attachments_data(data, {}))


def test_multiplier_bounds_are_enforced():
    data = good_spec()
    data["attachments"]["suppressor"]["effects"] = {"mag_multiplier": 0.5}
    assert any("mag_multiplier" in e for e in validate_attachments_data(data, {}))


def test_shipped_attachments_load_and_fit():
    registry = ContentRegistry.load()
    assert {"suppressor", "extended_mag", "choke_tube"} <= set(registry.attachments)
    choke = registry.attachments["choke_tube"]
    assert choke.fits(registry.weapon("falken_870p"))
    assert not choke.fits(registry.weapon("berkel_ar15"))
    assert registry.attachments["suppressor"].fits(registry.weapon("grenner_p9"))


def test_missing_attachments_file_is_empty_catalog(tmp_path):
    import shutil

    from iron_front.server.content.loader import DEFAULT_CONTENT_DIR

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    (content_dir / "attachments.json").unlink()
    registry = ContentRegistry.load(content_dir)
    assert registry.attachments == {}


def test_a_bad_attachments_file_fails_strict_load(tmp_path):
    import shutil

    from iron_front.server.content.loader import DEFAULT_CONTENT_DIR

    content_dir = tmp_path / "content"
    shutil.copytree(DEFAULT_CONTENT_DIR, content_dir)
    (content_dir / "attachments.json").write_text('{"attachments": {}}')
    with pytest.raises(ContentError):
        ContentRegistry.load(content_dir)


# --- server wiring ----------------------------------------------------------------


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


@pytest.fixture
def payer(server: Server):
    """An entity whose persistence and points budget are in-memory only."""
    entity = server.world.spawn()
    entity.player_id = str(uuid.uuid4())
    server.player_xp[entity.entity_id] = 4000  # 8 points
    persisted: list[str] = []

    async def fake_persist(player_id: str, attachment_id: str, weapon_id: str) -> bool:
        persisted.append(f"{attachment_id}@{weapon_id}")
        return True

    server._persist_attachment = fake_persist  # type: ignore[method-assign]
    server._persisted_keys = persisted  # type: ignore[attr-defined]
    server._equip_spawn_kit(entity.entity_id)
    return entity


async def test_buy_attaches_and_reequips(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(
        payer.entity_id, Intent(kind="attachment", data={"action": "buy", "name": "suppressor"})
    )

    assert any("Suppressor attached to the Grenner P9." in t for t in texts_to(payer.entity_id, server))
    state = server.weapon_states[payer.entity_id]
    assert state.config.silenced is True
    # shared budget with skills: 8 - 3
    assert server._skill_points(payer.entity_id) == 5
    assert "5 skill points left" in texts_to(payer.entity_id, server)[-1]


async def test_buy_persists_the_pairing_key(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(
        payer.entity_id, Intent(kind="attachment", data={"action": "buy", "name": "suppressor"})
    )
    assert "suppressor@grenner_p9" in server._persisted_keys  # type: ignore[attr-defined]


async def test_extended_mag_widens_the_magazine(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(
        payer.entity_id,
        Intent(kind="attachment", data={"action": "buy", "name": "extended_mag"}),
    )
    state = server.weapon_states[payer.entity_id]
    assert state.config.mag_size == 15  # ceil(12 * 1.25)
    assert state.ammo == 15


async def test_buy_refuses_an_attachment_that_doesnt_fit(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(
        payer.entity_id,
        Intent(kind="attachment", data={"action": "buy", "name": "choke_tube"}),
    )
    assert "doesn't fit the Grenner P9" in texts_to(payer.entity_id, server)[-1]


async def test_buy_refuses_a_duplicate(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    server.attachments_of[payer.entity_id] = {"grenner_p9": {"suppressor"}}
    await server._handle_attachment(
        payer.entity_id, Intent(kind="attachment", data={"action": "buy", "name": "suppressor"})
    )
    assert "already has a Suppressor" in texts_to(payer.entity_id, server)[-1]


async def test_buy_refuses_without_points(server: Server, payer):
    server.player_xp[payer.entity_id] = 500  # 1 point
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(
        payer.entity_id, Intent(kind="attachment", data={"action": "buy", "name": "suppressor"})
    )
    assert "Not enough skill points for Suppressor: need 3, have 1." in texts_to(
        payer.entity_id, server
    )


async def test_attachments_share_the_skill_budget(server: Server, payer):
    from iron_front.server.skills import SkillSet

    server.player_xp[payer.entity_id] = 1500  # 3 points
    server.skill_sets[payer.entity_id] = SkillSet()
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    # skills see the attachment spend before anything is bought
    assert points_available(
        1500, server.content.skills, server.skill_sets[payer.entity_id],
        extra_spent=server._attachment_spend(payer.entity_id),
    ) == 3
    await server._handle_attachment(
        payer.entity_id, Intent(kind="attachment", data={"action": "buy", "name": "suppressor"})
    )
    # after buying (3 points), the same player can't afford a 2-point skill
    assert server._skill_points(payer.entity_id) == 0


async def test_list_sends_rows_for_the_current_weapon(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(payer.entity_id, Intent(kind="attachment", data={"action": "list"}))
    announce = last_announce(payer.entity_id, server)
    assert announce.kind == "attachments"
    assert announce.data["weapon_id"] == "grenner_p9"
    fits = {e["id"]: e["fits"] for e in announce.data["attachments"]}
    assert fits["suppressor"] is True
    assert fits["choke_tube"] is False


async def test_switching_back_reapplies_attachments(server: Server, payer):
    server.weapon_states[payer.entity_id] = WeaponState(
        config=server.content.weapon("grenner_p9")
    )
    await server._handle_attachment(
        payer.entity_id, Intent(kind="attachment", data={"action": "buy", "name": "suppressor"})
    )
    # switch away...
    await server.handle_intent(
        payer.entity_id, Intent(kind="switch_weapon", data={"weapon_id": "berkel_ar15"})
    )
    assert server.weapon_states[payer.entity_id].config.silenced is False
    # ...and back -- the pairing is account property, so it re-applies
    await server.handle_intent(
        payer.entity_id, Intent(kind="switch_weapon", data={"weapon_id": "grenner_p9"})
    )
    assert server.weapon_states[payer.entity_id].config.silenced is True


async def test_disconnect_drops_the_attachment_cache(server: Server, payer):
    server.attachments_of[payer.entity_id] = {"grenner_p9": {"suppressor"}}
    server._forget_entity(payer.entity_id)
    assert payer.entity_id not in server.attachments_of


async def test_tree_off_error_when_no_attachments(server: Server, payer):
    server.content.attachments = {}
    await server._handle_attachment(payer.entity_id, Intent(kind="attachment", data={"action": "list"}))
    assert "no attachments" in texts_to(payer.entity_id, server)[-1]
