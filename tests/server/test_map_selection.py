from __future__ import annotations

from iron_front.common.protocol import Announce, Intent
from iron_front.server import map_selection
from iron_front.server.content.loader import ContentRegistry
from iron_front.server.lobby import MapLobby


async def test_map_selection_advertises_catalog_and_rejects_unknown_map(monkeypatch):
    incoming = iter(
        [
            Intent(kind="move"),
            Intent(kind="select_map", data={"map_id": "missing"}),
            Intent(kind="select_map", data={"map_id": "harbor"}),
        ]
    )
    sent: list[Announce] = []

    async def fake_read(_reader, _channel):
        return next(incoming)

    async def fake_send(_writer, message, _channel):
        sent.append(message)

    monkeypatch.setattr(map_selection, "read_secure_message", fake_read)
    monkeypatch.setattr(map_selection, "send_secure_message", fake_send)

    selected = await map_selection.await_map_selection(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        {
            "harbor": {"id": "harbor", "name": "The Harbor", "player_count": 2},
            "valley": {"id": "valley", "name": "Combined Arms Valley", "player_count": 0},
        },
    )

    assert selected == "harbor"
    assert sent[0].kind == "map_list"
    assert sent[0].data["maps"] == [
        {"id": "harbor", "name": "The Harbor", "player_count": 2},
        {"id": "valley", "name": "Combined Arms Valley", "player_count": 0},
    ]
    assert [message.kind for message in sent[1:]] == ["map_error", "map_error"]


async def test_map_selection_returns_none_when_client_disconnects(monkeypatch):
    async def fake_read(_reader, _channel):
        return None

    async def fake_send(_writer, _message, _channel):
        return None

    monkeypatch.setattr(map_selection, "read_secure_message", fake_read)
    monkeypatch.setattr(map_selection, "send_secure_message", fake_send)

    selected = await map_selection.await_map_selection(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        {"harbor": {"id": "harbor", "name": "The Harbor"}},
    )
    assert selected is None


def test_lobby_hosts_every_shipped_map():
    registry = ContentRegistry.load()
    lobby = MapLobby()

    assert set(lobby.servers) == set(registry.map_paths)
    assert lobby.map_names["proving_ground"] == "Proving Ground"

    catalog = lobby.map_catalog()
    river = catalog["river_crossing"]
    assert river["style"] == "Combined arms"
    assert river["player_count"] == 0
    assert river["width"] == 320
    assert "Ground" in river["domains"]
    assert river["vehicles"]
