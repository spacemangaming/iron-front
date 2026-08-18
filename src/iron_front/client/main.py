"""Bare client stub (§9 milestone 1): register, move, print server state as text.

No wx/accessible_output2/FMOD yet -- those land in Phase 1 once this loop
is proven.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import uuid

from iron_front.client.dll_bootstrap import bootstrap

bootstrap()  # must run before any ctypes-backed import (pyfmodex, SRAL) lands here in Phase 1

from iron_front.common.protocol import Announce, Intent, encode, read_message

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.client")


async def listen(reader: asyncio.StreamReader) -> None:
    while True:
        message = await read_message(reader)
        if message is None:
            log.info("server closed connection")
            return
        log.info("recv: %s", message)
        if isinstance(message, Announce) and message.kind == "auth_error":
            log.error("auth failed: %s", message.text)
            return


async def run(host: str, port: int, username: str | None, password: str) -> None:
    reader, writer = await asyncio.open_connection(host, port)
    log.info("connected to %s:%d", host, port)

    username = username or f"guest_{uuid.uuid4().hex[:8]}"
    writer.write(
        encode(
            Intent(
                kind="register",
                data={"username": username, "email": f"{username}@example.com", "password": password},
            )
        )
    )
    await writer.drain()

    listen_task = asyncio.create_task(listen(reader))

    # Demo: nudge position once so the tick loop has something to broadcast.
    writer.write(encode(Intent(kind="move", data={"dx": 1.0, "dy": 0.0})))
    await writer.drain()

    await listen_task
    writer.close()
    await writer.wait_closed()


def main() -> None:
    parser = argparse.ArgumentParser(description="Iron Front bare client stub")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--username", default=None, help="defaults to a random guest name")
    parser.add_argument("--password", default="password")
    args = parser.parse_args()
    asyncio.run(run(args.host, args.port, args.username, args.password))


if __name__ == "__main__":
    main()
