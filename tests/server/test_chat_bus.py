"""Global chat across workers (Phase 3.4): a message typed on one
zone worker reaches subscribers on every other worker exactly once,
via the chat:global topic. Uses the real player flow -- everyone
attaches on the spawn-area worker, then two of them walk across the
boundary into worker B (Phase 3.3 handoff)."""
from __future__ import annotations

import asyncio
import uuid

import pytest_asyncio

from iron_front.common.ipc import (
    IpcClient,
    IpcHub,
    decode_game_message,
    topic_for_worker,
)
from iron_front.common.protocol import Intent
from iron_front.server.main import Server
from iron_front.server.region import RegionGrid
from iron_front.server.worker import ZoneWorker, worker_name_for_region

REGION_EDGE = 100.0  # grid is 200 wide, 2 columns
INSIDE_B = 150.0


@pytest_asyncio.fixture
async def cluster():
    hub = IpcHub()
    port = await hub.start("127.0.0.1", 0)
    grid = RegionGrid(200.0, 100.0, cols=2)
    worker_a = ZoneWorker(worker_name_for_region(0), 0, grid, Server())
    worker_b = ZoneWorker(worker_name_for_region(1), 1, grid, Server())
    await worker_a.start("127.0.0.1", port)
    await worker_b.start("127.0.0.1", port)
    yield worker_a, worker_b, port
    await worker_a.stop()
    await worker_b.stop()
    await hub.stop()


async def _attach_on_a(worker_a: ZoneWorker, hub_port: int, username: str) -> str:
    sender = IpcClient(f"fake-gateway-{username}")
    await sender.connect("127.0.0.1", hub_port, set())
    player_id = uuid.uuid4()
    await sender.publish(
        topic_for_worker(worker_a.name),
        {"type": "attach", "player_id": str(player_id), "username": username},
    )
    for _ in range(200):
        await asyncio.sleep(0.05)
        if worker_a.server.entity_for_player(str(player_id)) is not None:
            return str(player_id)
    raise AssertionError(f"{username}'s attach never completed")


async def _wait_for(worker: ZoneWorker, player_id: str, timeout: float = 15.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        entity = worker.server.entity_for_player(player_id)
        if (
            entity is not None
            and entity.entity_id in worker.server.clients
            and entity.entity_id in worker._relay_tasks
        ):
            return entity
        await asyncio.sleep(0.05)
    raise AssertionError(f"{player_id} never arrived at {worker.name}")


async def _collect_chats(observer: IpcClient, player_ids: set[str], seconds: float = 0.8) -> dict[str, list]:
    """Chat frames the workers relayed toward the gateway, grouped by
    player (in the worker topology the relay drains the queue). One
    shared pass -- the stream is consumed once, so per-player windows
    would swallow each other's frames."""
    collected: dict[str, list] = {pid: [] for pid in player_ids}
    deadline = asyncio.get_event_loop().time() + seconds
    while asyncio.get_event_loop().time() < deadline:
        try:
            payload = await asyncio.wait_for(observer.receive(), timeout=0.1)
        except TimeoutError:
            continue
        if payload is None or payload.get("player_id") not in collected:
            continue
        message = decode_game_message(payload["message"])
        if getattr(message, "kind", "") == "chat":
            collected[payload["player_id"]].append(message)
    return collected


async def test_global_chat_spans_workers(cluster):
    worker_a, worker_b, port = cluster
    bob_pid = await _attach_on_a(worker_a, port, "bob")
    carol_pid = await _attach_on_a(worker_a, port, "carol")
    dave_pid = await _attach_on_a(worker_a, port, "dave")

    # carol and dave cross the seam; bob stays on A
    worker_a.server.entity_for_player(carol_pid).x = INSIDE_B
    worker_a.server.entity_for_player(dave_pid).x = INSIDE_B
    await _wait_for(worker_b, carol_pid)
    dave = await _wait_for(worker_b, dave_pid)
    bob = await _wait_for(worker_a, bob_pid)
    # dave listens to a different language channel
    worker_b.server.chat_channels[dave.entity_id] = "de"
    # observe at the gateway side: the relay drains each connection
    observer = IpcClient("chat-observer")
    await observer.connect("127.0.0.1", port, {topic_for_worker("gateway")})
    await asyncio.sleep(0.05)

    await worker_a.server.handle_intent(
        bob.entity_id,
        Intent(kind="chat", data={"scope": "global", "text": "hello across the seam"}),
    )
    chats = await _collect_chats(observer, {bob_pid, carol_pid, dave_pid})
    bob_chats, carol_chats, dave_chats = (
        chats[bob_pid],
        chats[carol_pid],
        chats[dave_pid],
    )
    assert len(bob_chats) == 1, "sender should hear the message exactly once"
    assert len(carol_chats) == 1, "cross-worker subscriber missed the message"
    assert "bob" in carol_chats[0].text
    assert dave_chats == [], "other-channel player must not receive it"
