from __future__ import annotations

import uuid

import pytest

from iron_front.server.db.repo.players import PlayerRepo, UsernameTakenError
from iron_front.server.db.repo.stats import StatsRepo


def _unique_username() -> str:
    return f"testuser_{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def player_repo(db_session):
    repo = PlayerRepo(db_session)
    created = []
    original_create = repo.create

    async def tracking_create(*args, **kwargs):
        player = await original_create(*args, **kwargs)
        created.append(player)
        return player

    repo.create = tracking_create  # type: ignore[method-assign]
    yield repo
    for player in created:
        await db_session.delete(player)
    await db_session.commit()


async def test_create_hashes_password_not_plaintext(player_repo):
    username = _unique_username()
    player = await player_repo.create(username, f"{username}@example.com", "hunter2")
    assert player.password_hash != "hunter2"
    assert player.password_hash.startswith("$argon2")


async def test_create_duplicate_username_raises(player_repo):
    username = _unique_username()
    await player_repo.create(username, f"{username}@example.com", "pw1")
    with pytest.raises(UsernameTakenError):
        await player_repo.create(username, "other@example.com", "pw2")


async def test_create_also_creates_stats_row(player_repo, db_session):
    username = _unique_username()
    player = await player_repo.create(username, f"{username}@example.com", "pw")
    stats = await StatsRepo(db_session).get(player.id)
    assert stats is not None
    assert stats.kills == 0
    assert stats.deaths == 0


async def test_authenticate_correct_password(player_repo):
    username = _unique_username()
    await player_repo.create(username, f"{username}@example.com", "correct horse")
    player = await player_repo.authenticate(username, "correct horse")
    assert player is not None
    assert player.username == username


async def test_authenticate_wrong_password_returns_none(player_repo):
    username = _unique_username()
    await player_repo.create(username, f"{username}@example.com", "correct horse")
    assert await player_repo.authenticate(username, "wrong password") is None


async def test_authenticate_unknown_username_returns_none(player_repo):
    assert await player_repo.authenticate("no_such_user_ever", "whatever") is None
