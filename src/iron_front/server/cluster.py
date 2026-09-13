"""In-process cluster entry point (dev / load-test target):

    python -m iron_front.server.cluster --regions 4 --port 8765

Starts one IPC hub, one gateway (client-facing TCP), and `regions`
zone workers over the real map extents. Set
IRON_FRONT_LOADTEST_AUTH=1 to admit `lt-*` logins without a database
(synthetic sessions for tools/loadtest.py).
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from iron_front.server.gateway import serve_cluster


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--regions", type=int, default=1)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    try:
        asyncio.run(serve_cluster(args.host, args.port, args.regions))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
