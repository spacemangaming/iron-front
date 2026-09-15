"""Gateway routing seams that don't need Postgres. The full
handshake-auth-relay path is covered by the e2e suite on a DB box;
here the gateway is driven at its bus-facing edges."""
from __future__ import annotations

import asyncio
import uuid

import pytest_asyncio

from iron_front.common.crypto import generate_keypair
from iron_front.common.ipc import (
    IpcHub,
    encode_game_message,
    topic_for_worker,
)
from iron_front.common.protocol import Announce
from iron_front.server import gateway as gateway_mod
from iron_front.server.gateway import Gateway
from iron_front.server.main import Server
from iron_front.server.region import RegionGrid
from iron_front.server.worker import ZoneWorker, worker_name_for_region


@pytest_asyncio.fixture
async def hub():
    hub = IpcHub()
    port = await hub.start("127.0.0.1", 0)
    yield hub, port
    await hub.stop()


class Recorder:
    def __init__(self) -> None:
        self.sent: list[object] = []

    async def __call__(self, writer, message, channel) -> None:
        self.sent.append(message)


async def test_worker_frames_route_back_to_the_client_socket(hub, monkeypatch):
    _hub, port = hub
    grid = RegionGrid(200.0, 100.0, cols=1)
    worker = ZoneWorker(worker_name_for_region(0), 0, grid, Server())
    gateway = Gateway(
        Server(), grid, hub=None, workers=[worker]  # type: ignore[arg-type]
    )
    recorder = Recorder()
    monkeypatch.setattr(gateway_mod, "send_secure_message", recorder)

    writer, channel = object(), object()
    player_id = str(uuid.uuid4())
    gateway.clients[player_id] = (writer, channel)
    gateway._running = True
    relay_task = asyncio.create_task(gateway._from_workers())

    await gateway.ipc.connect("127.0.0.1", port, {topic_for_worker("gateway")})
    await worker.ipc.connect("127.0.0.1", port, set())
    await asyncio.sleep(0.05)

    welcome = Announce(kind="welcome", data={"entity_id": 7})
    await worker.ipc.publish(
        topic_for_worker("gateway"),
        {"player_id": player_id, "message": encode_game_message(welcome)},
    )
    for _ in range(20):
        await asyncio.sleep(0.05)
        if recorder.sent:
            break
    assert recorder.sent and recorder.sent[0] == welcome
    assert gateway.clients[player_id] == (writer, channel)  # socket never moved

    # frames for a player the gateway doesn't know are dropped quietly
    await worker.ipc.publish(
        topic_for_worker("gateway"),
        {"player_id": str(uuid.uuid4()), "message": encode_game_message(welcome)},
    )
    await asyncio.sleep(0.1)
    assert len(recorder.sent) == 1

    gateway._running = False
    relay_task.cancel()
    await gateway.ipc.close() if hasattr(gateway.ipc, "close") else None


async def test_new_players_land_on_the_spawn_area_worker():
    grid = RegionGrid(200.0, 100.0, cols=2)
    workers = {
        worker_name_for_region(rid): ZoneWorker(
            worker_name_for_region(rid), rid, grid, Server()
        )
        for rid in range(2)
    }
    gateway = Gateway(
        Server(), grid, hub=None, workers=list(workers.values())  # type: ignore[arg-type]
    )
    chosen = gateway._worker_for(uuid.uuid4())
    assert chosen.name == worker_name_for_region(0)
    assert gateway.clients == {} and gateway.routes == {}
    # channels stay per-connection; nothing here needs a real keypair
    generate_keypair()
