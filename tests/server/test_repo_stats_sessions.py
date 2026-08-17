from __future__ import annotations

import uuid

import pytest

from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.db.repo.sessions import SessionRepo
from iron_front.server.db.repo.stats import StatsRepo


def _unique_username() -> str:
    return f"testuser_{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def player(db_session):
    username = _unique_username()
    p = await PlayerRepo(db_session).create(username, f"{username}@example.com", "pw")
    yield p
    await db_session.delete(p)
    await db_session.commit()


async def test_record_kill_increments(player, db_session):
    repo = StatsRepo(db_session)
    await repo.record_kill(player.id)
    await repo.record_kill(player.id)
    stats = await repo.get(player.id)
    assert stats.kills == 2


async def test_record_death_increments(player, db_session):
    repo = StatsRepo(db_session)
    await repo.record_death(player.id)
    stats = await repo.get(player.id)
    assert stats.deaths == 1


async def test_get_unknown_player_returns_none(db_session):
    repo = StatsRepo(db_session)
    assert await repo.get(uuid.uuid4()) is None


async def test_session_start_and_end(player, db_session):
    repo = SessionRepo(db_session)
    session_row = await repo.start(player.id)
    assert session_row.ended_at is None

    await repo.end(session_row.id)
    await db_session.refresh(session_row)
    assert session_row.ended_at is not None
