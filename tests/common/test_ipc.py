"""IPC hub/client (Phase 3.2/3.4 foundation): topic fan-out over real
in-process sockets -- workers never mesh, the hub routes."""
import asyncio

import pytest
import pytest_asyncio

from iron_front.common.ipc import (
    MAX_IPC_FRAME_SIZE,
    IpcClient,
    IpcHub,
    read_message,
    topic_for_worker,
    topic_for_zone,
)


@pytest_asyncio.fixture
async def hub():
    hub = IpcHub()
    port = await hub.start("127.0.0.1", 0)
    yield hub, port
    await hub.stop()


async def test_hello_and_direct_delivery(hub):
    hub_obj, port = hub
    alice = IpcClient("alice")
    await alice.connect("127.0.0.1", port, {topic_for_worker("alice")})
    bob = IpcClient("bob")
    await bob.connect("127.0.0.1", port, {topic_for_worker("bob")})
    await asyncio.sleep(0.05)
    assert set(hub_obj.connections) == {"alice", "bob"}

    await bob.publish(topic_for_worker("alice"), {"kind": "ping", "n": 1})
    message = await asyncio.wait_for(alice.receive(), timeout=2)
    assert message == {"kind": "ping", "n": 1}


async def test_sender_does_not_receive_its_own_publish(hub):
    _hub_obj, port = hub
    alice = IpcClient("alice")
    await alice.connect("127.0.0.1", port, {"chat:global"})
    await asyncio.sleep(0.05)
    await alice.publish("chat:global", {"text": "hello"})
    try:
        await asyncio.wait_for(alice.receive(), timeout=0.2)
        raise AssertionError("own publish came back")
    except TimeoutError:
        pass


async def test_zone_topic_fans_out_to_all_subscribers_except_sender(hub):
    _hub_obj, port = hub
    a = IpcClient("a")
    await a.connect("127.0.0.1", port, {topic_for_zone(0), topic_for_zone(1)})
    b = IpcClient("b")
    await b.connect("127.0.0.1", port, {topic_for_zone(0)})
    c = IpcClient("c")
    await c.connect("127.0.0.1", port, set())
    await asyncio.sleep(0.05)

    await a.publish(topic_for_zone(0), {"entity": 7})
    got_b = await asyncio.wait_for(b.receive(), timeout=2)
    assert got_b == {"entity": 7}
    # c isn't subscribed to zone:0, a doesn't hear itself
    try:
        await asyncio.wait_for(c.receive(), timeout=0.2)
        raise AssertionError("c got a zone:0 message")
    except TimeoutError:
        pass


async def test_worker_disconnect_cleans_up(hub):
    hub_obj, port = hub
    alice = IpcClient("alice")
    await alice.connect("127.0.0.1", port, set())
    await asyncio.sleep(0.05)
    alice._writer.close()  # type: ignore[union-attr]
    await asyncio.sleep(0.05)
    assert "alice" not in hub_obj.connections


async def test_read_message_rejects_oversized_frame_before_buffering():
    reader = asyncio.StreamReader()
    reader.feed_data((MAX_IPC_FRAME_SIZE + 1).to_bytes(4, "big"))

    with pytest.raises(ValueError, match="IPC frame length"):
        await read_message(reader)
