"""The web content admin panel (replaces the wx weapon/vehicle editors):
login (both the OWNER_USERNAMES env bootstrap and a real DB-granted
role), permission gating, get/list/publish for weapons and vehicles,
hot-reload, and rollback on a registry-breaking publish."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from iron_front.server.content.loader import ContentError
from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.db.repo.staff import StaffRepo
from iron_front.server.main import Server
from iron_front.server.web_admin import create_web_admin_app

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


def _unique_username() -> str:
    return f"webadmin_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def server(tmp_path):
    """A Server whose content dir is a COPY of the shipped content, so a
    test publish can't corrupt the real tree."""
    content_dir = tmp_path / "content"
    shutil.copytree(Path("content"), content_dir)
    return Server(content_dir=content_dir)


@pytest.fixture
async def client(server):
    from iron_front.server.db import session as server_db_session

    app = create_web_admin_app(server)
    async with TestClient(TestServer(app)) as client:
        yield client
    # web_admin.py opens sessions from the module-level engine in
    # iron_front.server.db.session, which pools asyncpg connections tied
    # to *this* test's event loop -- see tests/server/conftest.py's
    # _stop_server for the same issue/fix on the game-protocol side.
    await server_db_session.engine.dispose()


async def _create_player(db_session, password: str = "hunter22"):
    username = _unique_username()
    player = await PlayerRepo(db_session).create(username, f"{username}@example.com", password)
    return player, username, password


async def _grant_owner_role(server, db_session, player_id) -> None:
    repo = StaffRepo(db_session)
    await repo.seed_roles(server.content.roles.as_tuples())
    await repo.set_role(player_id, "owner")


async def test_login_rejects_wrong_password(client, db_session):
    _player, username, _password = await _create_player(db_session)
    resp = await client.post("/api/login", json={"username": username, "password": "wrong"})
    assert resp.status == 401


async def test_login_rejects_a_plain_player_without_content_publish(client, db_session):
    _player, username, password = await _create_player(db_session)
    resp = await client.post("/api/login", json={"username": username, "password": password})
    assert resp.status == 403


async def test_login_via_owner_usernames_bootstrap(client, db_session, monkeypatch):
    _player, username, password = await _create_player(db_session)
    monkeypatch.setattr("iron_front.server.main.OWNER_USERNAMES", frozenset({username}))
    resp = await client.post("/api/login", json={"username": username, "password": password})
    assert resp.status == 200
    data = await resp.json()
    assert data["ok"] is True
    assert data["username"] == username


async def test_login_via_real_db_owner_role(server, client, db_session):
    player, username, password = await _create_player(db_session)
    await _grant_owner_role(server, db_session, player.id)
    resp = await client.post("/api/login", json={"username": username, "password": password})
    assert resp.status == 200


async def test_protected_routes_require_a_session(client):
    resp = await client.get("/api/weapons")
    assert resp.status == 401


async def test_logout_clears_the_session(server, client, db_session):
    player, username, password = await _create_player(db_session)
    await _grant_owner_role(server, db_session, player.id)
    await client.post("/api/login", json={"username": username, "password": password})
    await client.post("/api/logout")
    resp = await client.get("/api/weapons")
    assert resp.status == 401


async def _logged_in_client(server, client, db_session):
    player, username, password = await _create_player(db_session)
    await _grant_owner_role(server, db_session, player.id)
    resp = await client.post("/api/login", json={"username": username, "password": password})
    assert resp.status == 200
    return client


async def test_list_and_get_weapons(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.get("/api/weapons")
    assert resp.status == 200
    ids = (await resp.json())["ids"]
    assert "grenner_p9" in ids

    resp = await client.get("/api/weapons/grenner_p9")
    assert resp.status == 200
    data = await resp.json()
    assert data["ok"] is True
    assert "weapon_id" not in data["doc"]  # derived from the filename, stripped


async def test_get_unknown_weapon_is_404(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.get("/api/weapons/not_a_real_weapon")
    assert resp.status == 404


async def test_publish_weapon_writes_and_hot_reloads(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.post(
        "/api/weapons/test_new_weapon", json={"doc": P9_DOC, "reason": "adding a test weapon"}
    )
    assert resp.status == 200
    data = await resp.json()
    assert data["ok"] is True

    target = server.content.content_dir / "weapons" / "test_new_weapon.json"
    assert target.exists()
    assert "test_new_weapon" in server.content.weapons  # hot-reloaded live


async def test_publish_weapon_rejects_invalid_doc(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    bad_doc = {**P9_DOC}
    del bad_doc["range"]
    resp = await client.post("/api/weapons/test_bad_weapon", json={"doc": bad_doc})
    assert resp.status == 422
    data = await resp.json()
    assert any("range" in e for e in data["errors"])
    assert not (server.content.content_dir / "weapons" / "test_bad_weapon.json").exists()


async def test_publish_weapon_rejects_a_bad_id(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.post("/api/weapons/Not-Valid!", json={"doc": P9_DOC})
    assert resp.status == 400


async def test_publish_weapon_rolls_back_on_registry_reload_failure(
    server, client, db_session, monkeypatch
):
    def boom(_content_dir):
        raise ContentError(["synthetic failure"])

    monkeypatch.setattr("iron_front.server.web_admin.ContentRegistry.load", staticmethod(boom))
    client = await _logged_in_client(server, client, db_session)
    resp = await client.post("/api/weapons/test_rollback_weapon", json={"doc": P9_DOC})
    assert resp.status == 422
    assert not (server.content.content_dir / "weapons" / "test_rollback_weapon.json").exists()


async def test_preview_weapon(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.post("/api/weapons/grenner_p9/preview", json={"doc": P9_DOC})
    assert resp.status == 200
    data = await resp.json()
    assert "Test fire" in data["report"]


async def test_list_get_and_publish_vehicle(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.get("/api/vehicles")
    assert resp.status == 200
    ids = (await resp.json())["ids"]
    assert "voss_scout_buggy" in ids

    resp = await client.get("/api/vehicles/voss_scout_buggy")
    assert resp.status == 200
    doc = (await resp.json())["doc"]
    assert "vehicle_id" not in doc

    new_doc = {**doc, "display_name": "Test Buggy 2"}
    resp = await client.post(
        "/api/vehicles/test_new_buggy", json={"doc": new_doc, "reason": "test"}
    )
    assert resp.status == 200
    assert "test_new_buggy" in server.content.vehicles


async def test_publish_vehicle_rejects_unknown_mounted_weapon(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    doc = {
        "display_name": "Bad Vehicle",
        "speed": 5,
        "turn_rate": 10,
        "hp": 100,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "not_a_real_weapon",
        "weapon_seat": "gunner",
    }
    resp = await client.post("/api/vehicles/test_bad_vehicle", json={"doc": doc})
    assert resp.status == 422


async def test_preview_vehicle_includes_mounted_weapon_report(server, client, db_session):
    client = await _logged_in_client(server, client, db_session)
    resp = await client.get("/api/vehicles/roskam_apc")
    doc = (await resp.json())["doc"]
    resp = await client.post("/api/vehicles/roskam_apc/preview", json={"doc": doc})
    assert resp.status == 200
    data = await resp.json()
    assert "Test drive" in data["report"]
    assert "Test fire" in data["report"]  # the mounted weapon's own report, appended


async def test_get_update_config(server, client, db_session, monkeypatch):
    monkeypatch.setenv("IRON_FRONT_FTP_HOST", "ftp.example.com")
    monkeypatch.setenv("IRON_FRONT_UPDATE_URL", "https://updates.example.com")
    client = await _logged_in_client(server, client, db_session)
    resp = await client.get("/api/updates/config")
    assert resp.status == 200
    data = await resp.json()
    assert data["ok"] is True
    assert data["ftp_host"] == "ftp.example.com"
    assert data["update_url"] == "https://updates.example.com"


async def test_publish_update_flow(server, client, db_session):
    from unittest.mock import AsyncMock, patch

    from aiohttp import FormData

    client = await _logged_in_client(server, client, db_session)

    server.broadcast_restart = AsyncMock()

    form = FormData()
    form.add_field("file", b"dummy-zip-bytes", filename="if-0.2.0.zip", content_type="application/zip")
    form.add_field("version", "0.2.0")
    form.add_field("update_type", "client")
    form.add_field("changelog", "Added updates through web panel")
    form.add_field("ftp_host", "ftp.example.com")
    form.add_field("restart_clients", "true")

    mock_result = {
        "ok": True,
        "version": "0.2.0",
        "update_type": "client",
        "uploaded_files": ["if-0.2.0.zip", "manifest.json", "manifest.json.sig"],
        "package_url": "https://updates.example.com/if-0.2.0.zip",
    }

    with patch("iron_front.server.web_admin.package_and_publish_update", return_value=mock_result):
        resp = await client.post("/api/updates/publish", data=form)
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        assert data["result"]["version"] == "0.2.0"
        server.broadcast_restart.assert_awaited_once_with(
            version="0.2.0",
            update_url="https://updates.example.com/if-0.2.0.zip",
            restart_client=True,
        )

