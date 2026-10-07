"""Full cluster over the wire, no database: gateway + 2 zone workers
in-process, one bot logged in through the real NaCl handshake using
the loadtest auth gate, delta flow verified across a boundary crossing
driven by tools/loadtest.py's own LoadClient machinery."""

from __future__ import annotations

import asyncio
import importlib.util
import pathlib
import uuid

import pytest
import pytest_asyncio
from aiohttp import ClientSession

from iron_front.server.gateway import serve_cluster

TOOLS = pathlib.Path(__file__).resolve().parents[2] / "tools" / "loadtest.py"
spec = importlib.util.spec_from_file_location("loadtest", TOOLS)
loadtest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loadtest)


@pytest.fixture
def loadtest_auth(monkeypatch):
    monkeypatch.setenv("IRON_FRONT_LOADTEST_AUTH", "1")


@pytest_asyncio.fixture
async def cluster(loadtest_auth):
    port = 20000 + uuid.uuid4().int % 20000
    admin_port = 20000 + uuid.uuid4().int % 20000
    site_port = 20000 + uuid.uuid4().int % 20000
    task = asyncio.create_task(
        serve_cluster(
            "127.0.0.1",
            port,
            regions=2,
            admin_port=admin_port,
            site_port=site_port,
        )
    )
    await asyncio.sleep(1.5)  # hub bind + gateway listen + worker connects
    yield {"game": port, "admin": admin_port, "site": site_port}
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


async def test_bot_lives_through_a_boundary_crossing(cluster):
    port = cluster["game"]
    stop = asyncio.Event()
    walker = loadtest.LoadClient(0, f"lt-{uuid.uuid4().hex[:8]}", "x", crosser=False)
    crosser = loadtest.LoadClient(1, f"lt-{uuid.uuid4().hex[:8]}", "x", crosser=True)

    async def run_window() -> None:
        await asyncio.sleep(12.0)
        stop.set()

    await asyncio.gather(
        walker.run("127.0.0.1", port, stop),
        crosser.run("127.0.0.1", port, stop),
        run_window(),
    )
    for bot in (walker, crosser):
        assert bot.error is None, f"{bot.username}: {bot.error}"
        assert bot.welcomed_at is not None
        assert bot.deltas >= 5, f"{bot.username} saw only {bot.deltas} deltas"
        assert bot.max_gap_s < 4.0, (
            f"{bot.username} went silent {bot.max_gap_s:.1f}s (a handoff or tick stall was visible)"
        )
    assert crosser.deltas >= 5 and crosser.intents > 50


async def test_cluster_starts_admin_and_public_site(cluster):
    async with ClientSession() as session:
        async with session.get(f"http://127.0.0.1:{cluster['admin']}/") as response:
            assert response.status == 200
            assert "Iron Front" in await response.text()
        async with session.get(f"http://127.0.0.1:{cluster['site']}/api/status") as response:
            assert response.status == 200
            status = await response.json()
    assert status["ok"] is True
    assert len(status["maps"]) == 1
