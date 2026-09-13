"""The data_edit intent (Phase 6.5): the server owns content/, the
owner's editor publishes over the wire, every publish is validated by
the boot-time gate, audited before it lands, and hot-reload rolls back
if the registry refuses the result."""

import json
from pathlib import Path

import pytest

from iron_front.common.protocol import Announce, Intent
from iron_front.server.content.loader import ContentRegistry
from iron_front.server.main import Server
from tests.server.test_staff_server import FakeConnection, make_staff

P9_DOC = {
    "bullet": True,
    "behavior": "hitscan",
    "category": "secondary",
    "fire_interval": 250,
    "auto": False,
    "range": 30,
    "min_damage": 14,
    "max_damage": 22,
    "spread": 3,
    "mag_size": 15,
    "reload_time": 1800,
    "display_name": "Grenner P9",
}


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A Server whose content dir is a COPY of the shipped content, so a
    test publish can't corrupt the real tree."""
    import shutil

    from iron_front.server.main import Server as RealServer

    content_dir = tmp_path / "content"
    shutil.copytree(Path("content"), content_dir)
    s = RealServer(content_dir=content_dir)
    captured: list[tuple[int, Announce]] = []

    async def fake_send(entity_id, announce):
        captured.append((entity_id, announce))

    s._send_announce = fake_send  # type: ignore[method-assign]

    async def fake_audit(*args, **kwargs):
        return True

    s._audit = fake_audit  # type: ignore[method-assign]
    s._captured = captured  # type: ignore[attr-defined]
    return s


def result_for(server: Server, entity_id: int) -> dict:
    for eid, announce in reversed(server._captured):  # type: ignore[attr-defined]
        if eid == entity_id and announce.kind == "data_edit_result":
            return announce.data or {}
    return {}


async def test_get_weapon_returns_the_server_doc(server: Server):
    editor = server.world.spawn(username="editor")
    server.clients[editor.entity_id] = FakeConnection()
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))

    await server._handle_data_edit(
        editor.entity_id,
        Intent(kind="data_edit", data={"action": "get_weapon", "weapon_id": "grenner_p9"}),
    )

    result = result_for(server, editor.entity_id)
    assert result["ok"] is True
    assert result["doc"]["display_name"] == "Grenner P9"
    assert "weapon_id" not in result["doc"]  # derived, not authored
    assert "silenced" not in result["doc"]  # runtime stamp, not authored


async def test_get_weapon_unknown_id(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    await server._handle_data_edit(
        editor.entity_id,
        Intent(kind="data_edit", data={"action": "get_weapon", "weapon_id": "nope"}),
    )
    assert result_for(server, editor.entity_id)["ok"] is False


async def test_publish_needs_content_publish(server: Server):
    player = server.world.spawn(username="player")
    await server._handle_data_edit(
        player.entity_id,
        Intent(kind="data_edit", data={"action": "publish_weapon", "weapon_id": "x", "doc": P9_DOC}),
    )
    assert "You don't have that power." in result_for(server, player.entity_id)["errors"][0]
    assert not (server.content.content_dir / "weapons" / "x.json").exists()


async def test_publish_refuses_an_invalid_doc(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    bad = {**P9_DOC, "max_damage": 1}
    await server._handle_data_edit(
        editor.entity_id,
        Intent(kind="data_edit", data={"action": "publish_weapon", "weapon_id": "new_gun", "doc": bad}),
    )
    result = result_for(server, editor.entity_id)
    assert result["ok"] is False
    assert any("max_damage" in e for e in result["errors"])
    assert not (server.content.content_dir / "weapons" / "new_gun.json").exists()


async def test_publish_refuses_an_unsafe_id(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    await server._handle_data_edit(
        editor.entity_id,
        Intent(kind="data_edit", data={"action": "publish_weapon", "weapon_id": "../evil", "doc": P9_DOC}),
    )
    assert result_for(server, editor.entity_id)["ok"] is False


async def test_publish_staged_writes_the_file(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    await server._handle_data_edit(
        editor.entity_id,
        Intent(
            kind="data_edit",
            data={"action": "publish_weapon", "weapon_id": "new_gun", "doc": P9_DOC},
        ),
    )
    written = server.content.content_dir / "weapons" / "new_gun.json"
    assert written.exists()
    assert json.loads(written.read_text())["display_name"] == "Grenner P9"
    result = result_for(server, editor.entity_id)
    assert result["ok"] is True and result["reloaded"] is False


async def test_publish_with_reload_swaps_the_registry(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    doc = {**P9_DOC, "max_damage": 99}
    await server._handle_data_edit(
        editor.entity_id,
        Intent(
            kind="data_edit",
            data={"action": "publish_weapon", "weapon_id": "new_gun", "doc": doc, "reload": True},
        ),
    )
    result = result_for(server, editor.entity_id)
    assert result["ok"] is True and result["reloaded"] is True
    # the live registry now serves the new stats...
    assert server.content.weapons["new_gun"].max_damage == 99
    # ...and so would a fresh boot of the same directory
    fresh = ContentRegistry.load(server.content.content_dir)
    assert fresh.weapons["new_gun"].max_damage == 99


async def test_hot_reload_failure_rolls_the_file_back(server: Server, monkeypatch):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))

    def broken_load(_content_dir):
        from iron_front.server.content.loader import ContentError

        raise ContentError(["synthetic registry failure"])

    monkeypatch.setattr("iron_front.server.main.ContentRegistry.load", broken_load)
    await server._handle_data_edit(
        editor.entity_id,
        Intent(
            kind="data_edit",
            data={"action": "publish_weapon", "weapon_id": "new_gun", "doc": P9_DOC, "reload": True},
        ),
    )
    result = result_for(server, editor.entity_id)
    assert result["ok"] is False
    assert "rolled back" in result["errors"][0]
    assert not (server.content.content_dir / "weapons" / "new_gun.json").exists()


# -- vehicles (6.6) ---------------------------------------------------------

JET_DOC = {
    "display_name": "Ostmark Attack Jet",
    "speed": 32,
    "turn_rate": 15,
    "hp": 120,
    "seats": ["driver"],
    "mounted_weapon_id": "roskam_m2hb",
    "weapon_seat": "driver",
    "turreted": False,
    "terrain": "air",
    "fixed_wing": True,
    "min_altitude": 8,
    "max_altitude": 60,
    "climb_rate": 9,
}


async def test_get_vehicle_returns_the_server_doc(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    await server._handle_data_edit(
        editor.entity_id,
        Intent(kind="data_edit", data={"action": "get_vehicle", "vehicle_id": "ostmark_attack_jet"}),
    )
    result = result_for(server, editor.entity_id)
    assert result["ok"] is True
    assert result["doc"]["display_name"] == "Ostmark Attack Jet"
    assert "vehicle_id" not in result["doc"]


async def test_publish_vehicle_cross_checks_the_weapon_roster(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    bad = {**JET_DOC, "mounted_weapon_id": "typo_gun"}
    await server._handle_data_edit(
        editor.entity_id,
        Intent(kind="data_edit", data={"action": "publish_vehicle", "vehicle_id": "new_jet", "doc": bad}),
    )
    result = result_for(server, editor.entity_id)
    assert result["ok"] is False
    assert any("typo_gun" in e for e in result["errors"])


async def test_publish_vehicle_with_reload_swaps_the_registry(server: Server):
    editor = server.world.spawn(username="editor")
    make_staff(server, editor.entity_id, 30, frozenset({"content_publish"}))
    doc = {**JET_DOC, "hp": 200}
    await server._handle_data_edit(
        editor.entity_id,
        Intent(
            kind="data_edit",
            data={"action": "publish_vehicle", "vehicle_id": "new_jet", "doc": doc, "reload": True},
        ),
    )
    result = result_for(server, editor.entity_id)
    assert result["ok"] is True and result["reloaded"] is True
    assert server.content.vehicles["new_jet"].hp == 200
    fresh = ContentRegistry.load(server.content.content_dir)
    assert fresh.vehicles["new_jet"].hp == 200
