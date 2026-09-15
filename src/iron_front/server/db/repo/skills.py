from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import PlayerSkill


class PlayerSkillRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def levels_for(self, player_id: uuid.UUID) -> dict[str, int]:
        """Purchased levels, keyed by content skill id. A player with no
        rows has an empty dict -- the tree is simply unspent."""
        result = await self.session.execute(
            select(PlayerSkill.skill_id, PlayerSkill.level).where(
                PlayerSkill.player_id == player_id
            )
        )
        return {skill_id: level for skill_id, level in result.all()}

    async def set_level(self, player_id: uuid.UUID, skill_id: str, level: int) -> None:
        """Upsert one skill's level. A level of 0 deletes the row -- a
        purchase never goes backward in practice, but the invariant
        "rows are exactly the nonzero purchases" is worth keeping."""
        if level <= 0:
            await self.session.execute(
                delete(PlayerSkill).where(
                    PlayerSkill.player_id == player_id, PlayerSkill.skill_id == skill_id
                )
            )
            await self.session.commit()
            return
        row = await self.session.get(PlayerSkill, (player_id, skill_id))
        if row is None:
            self.session.add(PlayerSkill(player_id=player_id, skill_id=skill_id, level=level))
        else:
            row.level = level
        await self.session.commit()
