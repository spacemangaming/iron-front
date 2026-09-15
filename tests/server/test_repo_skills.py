"""PlayerSkillRepo (Phase 4.4) -- Postgres-gated like the other repo
tests (skipped when IRON_FRONT_TEST_DATABASE_URL isn't reachable)."""
from __future__ import annotations

import pytest

from iron_front.server.db.repo.players import PlayerRepo
from iron_front.server.db.repo.skills import PlayerSkillRepo


@pytest.fixture
async def player(db_session):
    username = f"skilluser_{__import__('uuid').uuid4().hex[:12]}"
    p = await PlayerRepo(db_session).create(username, f"{username}@example.com", "pw")
    yield p
    await db_session.delete(p)
    await db_session.commit()


async def test_a_new_player_has_no_purchased_levels(player, db_session):
    assert await PlayerSkillRepo(db_session).levels_for(player.id) == {}


async def test_set_level_upserts(player, db_session):
    repo = PlayerSkillRepo(db_session)
    await repo.set_level(player.id, "quick_reload", 1)
    await repo.set_level(player.id, "quick_reload", 2)
    await repo.set_level(player.id, "steady_aim", 1)
    levels = await repo.levels_for(player.id)
    assert levels == {"quick_reload": 2, "steady_aim": 1}


async def test_setting_zero_deletes_the_row(player, db_session):
    repo = PlayerSkillRepo(db_session)
    await repo.set_level(player.id, "quick_reload", 2)
    await repo.set_level(player.id, "quick_reload", 0)
    assert await repo.levels_for(player.id) == {}


async def test_inventory_repo_stores_attachment_keys(player, db_session):
    from iron_front.server.db.repo.inventory import InventoryRepo

    repo = InventoryRepo(db_session)
    await repo.add(player.id, "suppressor@grenner_p9")
    await repo.add(player.id, "suppressor@grenner_p9")  # idempotent
    await repo.add(player.id, "extended_mag@berkel_ar15")
    assert await repo.keys_for(player.id) == {
        "suppressor@grenner_p9",
        "extended_mag@berkel_ar15",
    }
    await repo.remove(player.id, "suppressor@grenner_p9")
    assert await repo.keys_for(player.id) == {"extended_mag@berkel_ar15"}
