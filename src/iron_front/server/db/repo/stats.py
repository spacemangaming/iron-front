from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import PlayerStats


class StatsRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, player_id: uuid.UUID) -> PlayerStats | None:
        result = await self.session.execute(
            select(PlayerStats).where(PlayerStats.player_id == player_id)
        )
        return result.scalar_one_or_none()

    async def record_kill(self, player_id: uuid.UUID) -> None:
        stats = await self.get(player_id)
        if stats is not None:
            stats.kills += 1
            await self.session.commit()

    async def record_death(self, player_id: uuid.UUID) -> None:
        stats = await self.get(player_id)
        if stats is not None:
            stats.deaths += 1
            await self.session.commit()
