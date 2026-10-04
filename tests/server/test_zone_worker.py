"""Zone worker + cluster seams (Phase 3.1-3.4): attach over the IPC
bus, intent routing in, relay out, and the invisible boundary handoff.
Auth itself needs Postgres (it's the gateway's job, tested with the
e2e suite on a DB box); everything here is the DB-less sim path."""
from __future__ import annotations

import asyncio
import uuid

import pytest_asyncio

from iron_front.common.ipc import (
    IpcClient,
    IpcHub,
    decode_game_message,
    encode_game_message,
    topic_for_worker,
)
from iron_front.common.protocol import Intent
from iron_front.server.main import Server
from iron_front.server.region import RegionGrid
from iron_front.server.worker import GATEWAY_NAME, ZoneWorker, worker_name_for_region


@pytest_asyncio.fixture
async def hub():
    hub = IpcHub()
    port = await hub.start("127.0.0.1", 0)
    yield hub, port
    await hub.stop()


async def make_worker(hub_port: int, region_id: int, cols: int = 2) -> ZoneWorker:
    grid = RegionGrid(200.0, 100.0, cols=cols)
    worker = ZoneWorker(worker_name_for_region(region_id), region_id, grid, Server())
    await worker.start("127.0.0.1", hub_port)
    return worker


async def gateway_side(hub_port: int, observe: bool = True) -> IpcClient:
    """The gateway's half, faked at the bus boundary: sends attach/
    intent/client_lost just like the real Gateway does, optionally
    observing the relay topic. (The hub excludes a sender from its own
    publishes, so commands MUST come from this separate connection.)"""
    client = IpcClient("fake-gateway")
    topics = {topic_for_worker(GATEWAY_NAME)} if observe else set()
    await client.connect("127.0.0.1", hub_port, topics)
    return client


async def drain_until(observer: IpcClient, predicate, timeout: float = 5.0):
    """Collect gateway-topic payloads until one matches."""
    deadline = asyncio.get_event_loop().time() + timeout
    last = None
    while asyncio.get_event_loop().time() < deadline:
        try:
            payload = await asyncio.wait_for(observer.receive(), timeout=0.5)
        except TimeoutError:
            continue
        if payload is None:
            continue
        last = payload
        if predicate(payload):
            return payload
    raise AssertionError(f"expected payload never arrived; last was {last}")


@pytest_asyncio.fixture
async def running_worker(hub):
    _hub, port = hub
    worker = await make_worker(port, region_id=0, cols=2)
    yield worker
    await worker.stop()


async def test_attach_relays_welcome_and_deltas(hub, running_worker):
    _hub, port = hub
    gateway = await gateway_side(port)
    await asyncio.sleep(0.05)

    player_id = uuid.uuid4()
    await gateway.publish(
        topic_for_worker(running_worker.name),
        {"type": "attach", "player_id": str(player_id), "username": "bob"},
    )
    welcome = await drain_until(
        gateway, lambda p: p["message"].get("t") == "announce" and p["message"]["kind"] == "welcome"
    )
    assert welcome["player_id"] == str(player_id)
    doc = decode_game_message(welcome["message"])
    assert doc.data["entity_id"] >= 1

    # the sim's tick keeps deltaing through the relay
    await drain_until(gateway, lambda p: p["message"].get("t") == "delta", timeout=5.0)


async def test_intents_reach_the_sim(hub, running_worker):
    _hub, port = hub
    gateway = await gateway_side(port)
    await asyncio.sleep(0.05)

    player_id = uuid.uuid4()
    await gateway.publish(
        topic_for_worker(running_worker.name),
        {"type": "attach", "player_id": str(player_id), "username": "bob"},
    )
    welcome = await drain_until(
        gateway, lambda p: p["message"].get("t") == "announce" and p["message"]["kind"] == "welcome"
    )
    entity_id = decode_game_message(welcome["message"]).data["entity_id"]
    entity = running_worker.server.world.entities[entity_id]
    start_x = entity.x

    await gateway.publish(
        topic_for_worker(running_worker.name),
        {
            "type": "intent",
            "player_id": str(player_id),
            "message": encode_game_message(Intent(kind="move", data={"dx": 1.0, "dy": 0.0})),
        },
    )
    for _ in range(40):
        await asyncio.sleep(0.05)
        if entity.x != start_x:
            break
    assert entity.x != start_x, "move intent never reached the sim"


async def test_boundary_handoff_moves_the_player_between_workers(hub):
    _hub, port = hub
    worker_a = await make_worker(port, region_id=0, cols=2)
    worker_b = await make_worker(port, region_id=1, cols=2)
    try:
        gateway = await gateway_side(port)
        await asyncio.sleep(0.05)

        player_id = uuid.uuid4()
        await gateway.publish(
            topic_for_worker(worker_a.name),
            {"type": "attach", "player_id": str(player_id), "username": "bob"},
        )
        await drain_until(
            gateway, lambda p: p["message"].get("t") == "announce"
        )

        # walk bob across the boundary into region 1 (x > 100)
        entity_a = worker_a.server.entity_for_player(str(player_id))
        assert entity_a is not None
        entity_a.x = 150.0

        for _ in range(60):
            await asyncio.sleep(0.1)
            entity_b = worker_b.server.entity_for_player(str(player_id))
            if (
                entity_b is not None
                and entity_b.entity_id in worker_b._relay_tasks
            ):
                break
        assert entity_b is not None, "handoff never arrived at worker B"
        assert entity_b.x == 150.0  # exact position -- no visible transition
        assert worker_a.server.entity_for_player(str(player_id)) is None
        assert worker_a.server.clients == {}  # session fully closed
        assert entity_b.entity_id in worker_b.server.clients
    finally:
        await worker_a.stop()
        await worker_b.stop()


async def test_client_lost_cleans_the_session(hub, running_worker):
    _hub, port = hub
    gateway = await gateway_side(port, observe=False)
    await asyncio.sleep(0.05)
    player_id = uuid.uuid4()
    await gateway.publish(
        topic_for_worker(running_worker.name),
        {"type": "attach", "player_id": str(player_id), "username": "bob"},
    )
    for _ in range(100):
        await asyncio.sleep(0.05)
        entity = running_worker.server.entity_for_player(str(player_id))
        if entity is not None and entity.entity_id in running_worker._relay_tasks:
            break
    assert entity is not None
    assert entity.entity_id in running_worker._relay_tasks

    await gateway.publish(
        topic_for_worker(running_worker.name),
        {"type": "client_lost", "player_id": str(player_id)},
    )
    for _ in range(20):
        await asyncio.sleep(0.05)
        if running_worker.server.entity_for_player(str(player_id)) is None:
            break
    assert running_worker.server.entity_for_player(str(player_id)) is None
