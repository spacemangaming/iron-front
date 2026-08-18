"""DB-backed fixtures. Requires IRON_FRONT_DATABASE_URL pointing at a live
Postgres with the migrations applied (see migrations/); tests here are
skipped if it isn't reachable, since not every dev box has Postgres set up.
"""
from __future__ import annotations

import os

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

DATABASE_URL = os.environ.get(
    "IRON_FRONT_DATABASE_URL",
    "postgresql+asyncpg://iron_front:iron_front@localhost:5432/iron_front",
)


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.connect():
            pass
    except Exception as exc:  # noqa: BLE001 -- environment probe, any failure means "skip"
        await engine.dispose()
        pytest.skip(f"Postgres not reachable at {DATABASE_URL}: {exc}")

    async_session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with async_session() as session:
        yield session
        # Roll back anything not committed by the test itself.
        await session.rollback()
    await engine.dispose()


async def _start_server(*, respawn_delay: float | None = None):
    from iron_front.server.main import Server

    kwargs = {} if respawn_delay is None else {"respawn_delay": respawn_delay}
    server_obj = Server(**kwargs)
    asyncio_server = await server_obj.start(host="127.0.0.1", port=0)
    port = asyncio_server.sockets[0].getsockname()[1]
    return server_obj, asyncio_server, port


async def _stop_server(server_obj, asyncio_server) -> None:
    from iron_front.server.db import session as server_db_session

    await server_obj.stop(asyncio_server)
    # Server.handle_client opens sessions from the module-level engine in
    # iron_front.server.db.session, which pools asyncpg connections tied
    # to *this* test's event loop. pytest-asyncio gives each test its own
    # loop, so a pooled connection reused by a later test's loop blows up
    # with "another operation is in progress" -- dispose it every time.
    await server_db_session.engine.dispose()


@pytest_asyncio.fixture
async def running_server(db_session):
    """An in-process Server bound to an ephemeral port on 127.0.0.1."""
    server_obj, asyncio_server, port = await _start_server()
    try:
        yield server_obj, port
    finally:
        await _stop_server(server_obj, asyncio_server)


@pytest_asyncio.fixture
async def running_server_fast_respawn(db_session):
    """Same as running_server, but with a short respawn delay for tests
    that need to observe an actual respawn without a multi-second wait."""
    server_obj, asyncio_server, port = await _start_server(respawn_delay=0.3)
    try:
        yield server_obj, port
    finally:
        await _stop_server(server_obj, asyncio_server)
