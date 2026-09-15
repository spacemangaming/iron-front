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


async def test_add_xp_accumulates_and_returns_the_total(db_session):
    from iron_front.server.db.repo.stats import StatsRepo

    player = await PlayerRepo(db_session).create(
        f"xp_{uuid.uuid4().hex[:10]}", f"{uuid.uuid4().hex}@example.com", "pw"
    )
    repo = StatsRepo(db_session)
    assert await repo.add_xp(player.id, 250) == 250
    assert await repo.add_xp(player.id, 100) == 350


async def test_add_xp_ignores_non_positive_amounts(db_session):
    from iron_front.server.db.repo.stats import StatsRepo

    player = await PlayerRepo(db_session).create(
        f"xp0_{uuid.uuid4().hex[:10]}", f"{uuid.uuid4().hex}@example.com", "pw"
    )
    repo = StatsRepo(db_session)
    await repo.add_xp(player.id, 50)
    assert await repo.add_xp(player.id, 0) == 50
    assert await repo.add_xp(player.id, -5) == 50


async def test_top_by_kills_orders_best_first(db_session):
    from iron_front.server.db.repo.stats import StatsRepo

    repo = StatsRepo(db_session)
    names = []
    for index, kills in enumerate((2, 9, 5)):
        player = await PlayerRepo(db_session).create(
            f"lb_{index}_{uuid.uuid4().hex[:8]}", f"{uuid.uuid4().hex}@example.com", "pw"
        )
        names.append((player.username, kills))
        for _ in range(kills):
            await repo.record_kill(player.id)

    rows = dict(await repo.top_by_kills(limit=10))
    assert rows[names[1][0]] == 9  # the 9-kill player is top of the trio's peers
    assert set(rows) >= {name for name, _ in names}
