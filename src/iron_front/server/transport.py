"""Player connections, address-agnostic (Phase 3.1/3.2).

Gameplay code (`main.py`) only ever asks a connection to `send()` a
protocol message or `close()`. In the single-process mode that's the
NaCl-secured TCP pair it has always been; in worker mode it's a queue
that the relay pumps across the IPC bus to the gateway, which holds
the real client socket. This is the "design the zone-worker boundary
in from day one" seam (README §3) -- the split later must not be a
rewrite.
"""
from __future__ import annotations

import asyncio
import logging

from iron_front.common.protocol import Announce, StateDelta

log = logging.getLogger(__name__)


class Connection:
    """One connected player."""

    async def send(self, message: Announce | StateDelta) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    @property
    def closed(self) -> bool:
        raise NotImplementedError


class SecureTcpConnection(Connection):
    """The classic shape: this process holds the client's socket and the
    established SecureChannel."""

    def __init__(self, writer: asyncio.StreamWriter, channel) -> None:
        self.writer = writer
        self.channel = channel
        self._closed = False

    async def send(self, message) -> None:
        from iron_front.common.protocol import send_secure_message

        if self._closed:
            return
        await send_secure_message(self.writer, message, self.channel)

    def close(self) -> None:
        self._closed = True
        self.writer.close()

    @property
    def closed(self) -> bool:
        return self._closed


class QueuedConnection(Connection):
    """Worker-side stand-in: outbound messages land on a queue that the
    worker's relay task ships to the gateway over the IPC bus."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        """Bounded on purpose: a stalled gateway must apply backpressure
        here (dropping deltas) rather than growing without limit. When
        the queue is full the oldest delta is dropped -- announces are
        never dropped (they carry kicks/bans/mutes)."""
        self._closed = False

    async def send(self, message) -> None:
        if self._closed:
            return
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            if isinstance(message, StateDelta):
                # drop the oldest queued delta to make room
                try:
                    self.queue.get_nowait()
                    self.queue.put_nowait(message)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass
            else:
                log.warning("connection queue full; dropping %s", type(message).__name__)

    def close(self) -> None:
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed
