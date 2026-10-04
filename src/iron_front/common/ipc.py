"""Worker-to-worker / gateway-to-worker messaging (Phase 3.1-3.4).

Deliberately boring: length-prefixed msgpack over asyncio TCP streams
(the same shape the client protocol frames with, minus the crypto --
inside one host there is no wire to eavesdrop on), plus a tiny hub for
topic fan-out.

The donor had no server topology at all (ZHA is one process), so there
is nothing to port; the design constraint comes from README §3: workers
must not talk to every other worker directly -- they publish topics to
the hub, the hub fans out to subscribers. Topics:

  "worker:<name>"   direct delivery (handoff payloads, hit forwarding)
  "zone:<region>"   everyone interested in a region (ghost sync)
  "chat:global"     long-range chat, staff chat, broadcast (3.4)

One process hosts the hub (the gateway); workers connect as clients.
Everything here is asyncio-native and in-process-testable with real
sockets.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import msgpack

log = logging.getLogger(__name__)

_HEADER_SIZE = 4  # big-endian uint32 length
MAX_IPC_FRAME_SIZE = 8 * 1024 * 1024


def _pack(message: dict) -> bytes:
    return msgpack.packb(message, use_bin_type=True, datetime=True)


def _unpack(data: bytes) -> dict:
    return msgpack.unpackb(data, raw=False)


async def send_message(writer: asyncio.StreamWriter, message: dict) -> None:
    data = _pack(message)
    writer.write(len(data).to_bytes(_HEADER_SIZE, "big") + data)
    await writer.drain()


async def read_message(reader: asyncio.StreamReader) -> dict | None:
    try:
        header = await reader.readexactly(_HEADER_SIZE)
        length = int.from_bytes(header, "big")
        if length > MAX_IPC_FRAME_SIZE:
            raise ValueError(f"IPC frame length {length} exceeds {MAX_IPC_FRAME_SIZE}")
        data = await reader.readexactly(length)
    except (asyncio.IncompleteReadError, ConnectionError):
        return None
    return _unpack(data)


@dataclass
class HubConnection:
    """One worker's connection inside the hub: its writer plus the
    topics it asked for."""

    name: str
    writer: asyncio.StreamWriter
    topics: set[str] = field(default_factory=set)


class IpcHub:
    """Accepts workers, routes published messages to topic subscribers.

    Routing rule (README: workers don't mesh): a message carries a
    topic; every connection subscribed to that topic receives it except
    the sender -- a worker already has its own state, echoing it back
    doubles its work for zero information."""

    def __init__(self) -> None:
        self.connections: dict[str, HubConnection] = {}
        self._server: asyncio.Server | None = None

    async def start(self, host: str = "127.0.0.1", port: int = 0) -> int:
        self._server = await asyncio.start_server(self._on_client, host, port)
        return self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        connections = list(self.connections.values())
        self.connections.clear()
        for connection in connections:
            connection.writer.close()
        if connections:
            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        *(connection.writer.wait_closed() for connection in connections),
                        return_exceptions=True,
                    ),
                    timeout=1.0,
                )
            except TimeoutError:
                log.warning("timed out closing %d IPC hub connection(s)", len(connections))

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        hello = await read_message(reader)
        if hello is None or hello.get("type") != "hello":
            writer.close()
            return
        name = str(hello["name"])
        connection = HubConnection(name=name, writer=writer, topics=set(hello.get("topics", [])))
        self.connections[name] = connection
        log.info("ipc hub: %s connected (%d topics)", name, len(connection.topics))
        try:
            while True:
                message = await read_message(reader)
                if message is None:
                    break
                await self.route(name, message)
        finally:
            self.connections.pop(name, None)
            writer.close()
            log.info("ipc hub: %s disconnected", name)

    async def route(self, sender: str, message: dict) -> None:
        topic = str(message.get("topic", ""))
        payload = message.get("payload", {})
        if not topic:
            return
        for connection in list(self.connections.values()):
            if connection.name == sender or topic not in connection.topics:
                continue
            try:
                await send_message(connection.writer, {"topic": topic, "payload": payload})
            except (ConnectionError, RuntimeError):
                self.connections.pop(connection.name, None)


class IpcClient:
    """A worker's end of the bus: subscribe to topics, publish, and
    iterate whatever arrives."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.topics: set[str] = set()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self, host: str, port: int, topics: set[str]) -> None:
        self.topics = set(topics)
        self._reader, self._writer = await asyncio.open_connection(host, port)
        await send_message(
            self._writer, {"type": "hello", "name": self.name, "topics": sorted(self.topics)}
        )

    async def publish(self, topic: str, payload: dict) -> None:
        if self._writer is None:
            return
        await send_message(self._writer, {"topic": topic, "payload": payload})

    async def receive(self) -> dict | None:
        """The next message routed to us, or None when the hub died."""
        if self._reader is None:
            return None
        message = await read_message(self._reader)
        if message is None:
            return None
        return message.get("payload")

    async def close(self) -> None:
        """Close the bus connection and release its stream deterministically."""
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is None:
            return
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
        except (ConnectionError, RuntimeError, TimeoutError):
            pass


def encode_game_message(message) -> dict:
    """Wire form for game protocol objects crossing the host-internal
    bus. Explicit fields, not dataclasses.asdict: the classes carry a
    msgpack-hostile Category enum, and this keeps the envelope shape
    owned in one place."""
    from iron_front.common.protocol import Announce, Intent, StateDelta

    if isinstance(message, Intent):
        return {"t": "intent", "kind": message.kind, "data": message.data}
    if isinstance(message, Announce):
        return {
            "t": "announce",
            "kind": message.kind,
            "text": message.text,
            "priority": message.priority,
            "data": message.data,
        }
    if isinstance(message, StateDelta):
        return {
            "t": "delta",
            "entities": message.entities,
            "events": message.events,
            "smoke": message.smoke,
            "vehicles": message.vehicles,
            "loot": message.loot,
            "removed": message.removed,
        }
    raise TypeError(f"cannot encode {type(message).__name__} over the IPC bus")


def decode_game_message(envelope: dict):
    from iron_front.common.protocol import Announce, Intent, StateDelta

    kind = envelope.get("t")
    if kind == "intent":
        return Intent(kind=envelope["kind"], data=envelope.get("data") or {})
    if kind == "announce":
        return Announce(
            kind=envelope.get("kind", ""),
            text=envelope.get("text", ""),
            priority=envelope.get("priority", "normal"),
            data=envelope.get("data") or {},
        )
    if kind == "delta":
        return StateDelta(
            entities=envelope.get("entities") or [],
            events=envelope.get("events") or [],
            smoke=envelope.get("smoke") or [],
            vehicles=envelope.get("vehicles") or [],
            loot=envelope.get("loot") or [],
            removed=envelope.get("removed") or [],
        )
    raise ValueError(f"unknown IPC message envelope type {kind!r}")


def topic_for_worker(name: str) -> str:
    return f"worker:{name}"


def topic_for_zone(region_id: int) -> str:
    return f"zone:{region_id}"


TOPIC_CHAT_GLOBAL = "chat:global"
"""Long-range chat, staff chat and broadcast (3.4) -- the one topic
every worker subscribes to, since a listener can be anywhere."""
