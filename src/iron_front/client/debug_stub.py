"""Bare debug/dev client: register, move, print server state as text.

No UI, no menu, no audio/speech -- connects and registers immediately on
startup. NOT the real client (that's client/main.py -> client/ui/shell.py,
the wx menu-driven one). This is a quick smoke-test/debug tool, kept
around because it's handy for exercising the server without wx (e.g. on
Linux, where wx isn't installed) -- run it explicitly by name so it's
never confused for the real thing:

    uv run python -m iron_front.client.debug_stub
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import uuid

from iron_front.client.dll_bootstrap import bootstrap

bootstrap()  # must run before any ctypes-backed import (pyfmodex, SRAL)

from iron_front.common.crypto import (
    SecureChannel,
    generate_keypair,
    perform_client_handshake,
    read_secure_message,
    send_secure_message,
    trusted_server_key_from_env,
)
from iron_front.common.protocol import Announce, Intent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.client.debug_stub")


async def listen(reader: asyncio.StreamReader, channel: SecureChannel) -> None:
    while True:
        message = await read_secure_message(reader, channel)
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
    channel = await perform_client_handshake(
        reader, writer, generate_keypair(), trusted_server_key_from_env()
    )

    username = username or f"guest_{uuid.uuid4().hex[:8]}"
    await send_secure_message(
        writer,
        Intent(
            kind="register",
            data={"username": username, "email": f"{username}@example.com", "password": password},
        ),
        channel,
    )

    listen_task = asyncio.create_task(listen(reader, channel))

    # Demo: nudge position once so the tick loop has something to broadcast.
    await send_secure_message(writer, Intent(kind="move", data={"dx": 1.0, "dy": 0.0}), channel)

    await listen_task
    writer.close()
    await writer.wait_closed()


def main() -> None:
    parser = argparse.ArgumentParser(description="Iron Front bare debug/dev client")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--username", default=None, help="defaults to a random guest name")
    parser.add_argument("--password", default="password")
    args = parser.parse_args()
    asyncio.run(run(args.host, args.port, args.username, args.password))


if __name__ == "__main__":
    main()
