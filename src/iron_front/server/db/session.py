"""Async engine/session factory (§4a). Each zone worker holds its own pool
once sharding lands (§3) -- for now there's a single worker, so one engine
is created per server process.
"""
from __future__ import annotations

import os

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

DATABASE_URL = os.environ.get(
    "IRON_FRONT_DATABASE_URL", "postgresql+asyncpg://iron_front:iron_front@localhost:5432/iron_front"
)
DB_TIMEOUT = float(os.environ.get("IRON_FRONT_DB_TIMEOUT", "0.5"))

engine = create_async_engine(DATABASE_URL, connect_args={"timeout": DB_TIMEOUT})
async_session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

