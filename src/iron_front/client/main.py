"""Bare client stub (§9 milestone 1): connect, move, print server state as text.

No wx/accessible_output2/FMOD yet -- those land in milestone 2 once this
loop is proven.
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from iron_front.common.protocol import Intent, encode, read_message

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iron_front.client")


async def listen(reader: asyncio.StreamReader) -> None:
    while True:
        message = await read_message(reader)
        if message is None:
            log.info("server closed connection")
            return
        log.info("recv: %s", message)


async def run(host: str, port: int) -> None:
    reader, writer = await asyncio.open_connection(host, port)
    log.info("connected to %s:%d", host, port)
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
    args = parser.parse_args()
    asyncio.run(run(args.host, args.port))


if __name__ == "__main__":
    main()
