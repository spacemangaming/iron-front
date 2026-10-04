"""Phase 3.6 load test: a synthetic crowd over the real wire.

    PYTHONPATH=src python tools/loadtest.py --port 8765 --players 1000 --seconds 120

Each bot performs the full client flow -- NaCl handshake, login (use
`lt-` usernames against a server running with
IRON_FRONT_LOADTEST_AUTH=1 and no database, or pre-registered
credentials with --password), welcome, then continuous movement.
A fraction of the bots are "crossers": they march back and forth
through the whole map so zone handoffs happen constantly; the exit
criterion is that a crossing is invisible -- deltas keep flowing with
no gap.

Metrics are client-observed (the crowd can't lie about its own
lag): per-bot delta cadence, worst silence gap, announce counts,
connection survival. The summary prints PASS/FAIL against the
milestone targets (see --targets defaults).

Inspired by ZHA's modules/utils/performance_monitor.py (interval
summaries, spike thresholds) -- but measuring from the outside.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import time

from iron_front.common.crypto import (
    generate_keypair,
    perform_client_handshake,
    read_secure_message,
    send_secure_message,
    trusted_server_key_from_env,
)
from iron_front.common.protocol import Announce, Intent, StateDelta

MOVE_INTERVAL_S = 0.05
WELCOME_TIMEOUT_S = 15.0


class LoadClient:
    """One synthetic player. Cheap on purpose: no world model, just
    counters -- hundreds of these per process is the point."""

    def __init__(self, index: int, username: str, password: str, crosser: bool) -> None:
        self.index = index
        self.username = username
        self.password = password
        self.crosser = crosser
        self.entity_id: int | None = None
        self.welcomed_at: float | None = None
        self.deltas = 0
        self.announces = 0
        self.intents = 0
        self.first_delta_at: float | None = None
        self.last_delta_at: float | None = None
        self.max_gap_s = 0.0
        self.error: str | None = None
        self._march_sign = 1.0

    async def run(self, host: str, port: int, stop: asyncio.Event) -> None:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 10.0)
            channel = await perform_client_handshake(
                reader, writer, generate_keypair(), trusted_server_key_from_env()
            )
            await send_secure_message(
                writer,
                Intent(kind="login", data={"username": self.username, "password": self.password}),
                channel,
            )
            catalog = await asyncio.wait_for(
                read_secure_message(reader, channel), WELCOME_TIMEOUT_S
            )
            if not isinstance(catalog, Announce) or catalog.kind != "map_list":
                self.error = "server did not offer a map list"
                return
            maps = catalog.data.get("maps", [])
            if not maps:
                self.error = "server offered no maps"
                return
            await send_secure_message(
                writer,
                Intent(kind="select_map", data={"map_id": maps[0]["id"]}),
                channel,
            )
            reader_task = asyncio.create_task(self._read_loop(reader, channel))
            if not await self._wait_welcome(stop):
                self.error = "no welcome in time"
                return
            mover = asyncio.create_task(self._move_loop(writer, channel, stop))
            await stop.wait()
            mover.cancel()
            reader_task.cancel()
            writer.close()
        except Exception as exc:  # noqa: BLE001 -- one bot failing is data, not a crash
            self.error = f"{type(exc).__name__}: {exc}"

    async def _wait_welcome(self, stop: asyncio.Event) -> bool:
        deadline = time.monotonic() + WELCOME_TIMEOUT_S
        while self.welcomed_at is None and time.monotonic() < deadline and not stop.is_set():
            await asyncio.sleep(0.05)
        return self.welcomed_at is not None

    async def _read_loop(self, reader: asyncio.StreamReader, channel) -> None:
        try:
            while True:
                message = await read_secure_message(reader, channel)
                if message is None:
                    self.error = "connection closed by server"
                    return
                now = time.monotonic()
                if isinstance(message, Announce) and message.kind == "welcome":
                    self.welcomed_at = now
                    continue
                if isinstance(message, StateDelta):
                    self.deltas += 1
                    if self.first_delta_at is None:
                        self.first_delta_at = now
                    if self.last_delta_at is not None:
                        self.max_gap_s = max(self.max_gap_s, now - self.last_delta_at)
                    self.last_delta_at = now
                    continue
                if isinstance(message, Announce):
                    self.announces += 1
        except asyncio.CancelledError:
            pass

    async def _move_loop(self, writer: asyncio.StreamWriter, channel, stop: asyncio.Event) -> None:
        """Crossers march one direction for a while, then turn around --
        over minutes that walks them across every region seam on the
        map. Walkers wander gently in place."""
        try:
            while not stop.is_set():
                if self.crosser:
                    if time.monotonic() % 40.0 < MOVE_INTERVAL_S * 2:
                        self._march_sign = -self._march_sign
                    dx, dy = 1.0 * self._march_sign, 0.0
                else:
                    dx, dy = (0.3, 0.1)
                await send_secure_message(
                    writer, Intent(kind="move", data={"dx": dx, "dy": dy}), channel
                )
                self.intents += 1
                await asyncio.sleep(MOVE_INTERVAL_S)
        except (ConnectionResetError, asyncio.CancelledError):
            pass


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * pct))]


async def main_async(args: argparse.Namespace) -> int:
    run_epoch = int(time.time())
    stop = asyncio.Event()
    crossers = max(1, args.players * args.crosser_pct // 100)
    clients = [
        LoadClient(
            i,
            args.username_format.format(i=i, epoch=run_epoch),
            args.password,
            crosser=i < crossers,
        )
        for i in range(args.players)
    ]

    async def ramp() -> None:
        batch = max(1, args.ramp)
        started = 0
        while started < len(clients) and not stop.is_set():
            wave = clients[started : started + batch]
            started += batch
            for client in wave:
                asyncio.create_task(client.run(args.host, args.port, stop))
            await asyncio.sleep(1.0)

    print(
        f"loadtest: {args.players} players ({crossers} crossers) -> {args.host}:{args.port} "
        f"for {args.seconds}s, ramp {args.ramp}/s"
    )
    start = time.monotonic()
    ramp_task = asyncio.create_task(ramp())
    await asyncio.sleep(args.seconds)
    stop.set()
    await asyncio.sleep(1.0)
    ramp_task.cancel()

    elapsed = time.monotonic() - start
    ok = [c for c in clients if c.error is None and c.welcomed_at is not None]
    failed = [c for c in clients if c.error is not None or c.welcomed_at is None]
    gaps = [c.max_gap_s for c in ok if c.deltas > 1]
    rates = [
        c.deltas / max(elapsed - (c.welcomed_at - start), 0.001) for c in ok if c.welcomed_at
    ]

    print(f"\n== summary after {elapsed:.0f}s ==")
    print(f"players ok: {len(ok)}/{len(clients)}  (failed: {len(failed)})")
    if ok:
        print(f"deltas/bot: min {min(c.deltas for c in ok)}, median {statistics.median(c.deltas for c in ok):.0f}, max {max(c.deltas for c in ok)}")
        print(f"delta rate/bot: median {statistics.median(rates):.2f}/s, min {min(rates):.2f}/s")
        print(f"worst silence gap: median {_percentile(gaps, 0.5):.2f}s, p95 {_percentile(gaps, 0.95):.2f}s, max {max(gaps) if gaps else 0:.2f}s")
    if failed:
        from collections import Counter

        for error, count in Counter(c.error for c in failed).most_common(5):
            print(f"  failure x{count}: {error}")

    targets_ok = True
    if len(ok) < args.players * 0.99:
        print(f"FAIL: only {len(ok)}/{args.players} bots stayed connected (target 99%)")
        targets_ok = False
    if gaps and max(gaps) > args.max_gap_s:
        print(f"FAIL: worst silence {max(gaps):.2f}s > {args.max_gap_s}s (a handoff was felt)")
        targets_ok = False
    if rates and statistics.median(rates) < args.min_rate:
        print(f"FAIL: median delta rate {statistics.median(rates):.2f}/s < {args.min_rate}/s (tick over budget?)")
        targets_ok = False
    if targets_ok:
        print("PASS: crowd held, deltas flowed, boundaries were silent")
    return 0 if targets_ok else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--players", type=int, default=100)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--crosser-pct", type=int, default=25)
    parser.add_argument("--ramp", type=int, default=20, help="new bots per second")
    parser.add_argument("--username-format", default="lt-{epoch}-{i}")
    parser.add_argument("--password", default="loadtest")
    parser.add_argument("--max-gap-s", type=float, default=2.0)
    parser.add_argument("--min-rate", type=float, default=0.5)
    asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    main()
