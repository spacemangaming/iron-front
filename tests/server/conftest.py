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
