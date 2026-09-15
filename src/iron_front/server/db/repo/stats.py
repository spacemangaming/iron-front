from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import Player, PlayerStats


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

    async def add_xp(self, player_id: uuid.UUID, amount: int) -> int:
        """Credit XP and return the persisted total -- the caller uses the
        return value only for logging; the authoritative live readout is
        the server's in-memory figure seeded from here at login. No-op for
        a player who has no stats row (defensive: create() always makes
        one) or a non-positive amount."""
        if amount <= 0:
            stats = await self.get(player_id)
            return stats.xp if stats is not None else 0
        stats = await self.get(player_id)
        if stats is None:
            return 0
        stats.xp += amount
        await self.session.commit()
        return stats.xp

    async def top_by_kills(self, limit: int = 5) -> list[tuple[str, int]]:
        """The leaderboard (Phase 4.1): (username, kills), best first.
        Kills rather than XP -- it's the only column every player can
        influence the same way, and the number newcomers understand."""
        result = await self.session.execute(
            select(Player.username, PlayerStats.kills)
            .join(PlayerStats, PlayerStats.player_id == Player.id)
            .order_by(PlayerStats.kills.desc(), Player.username)
            .limit(limit)
        )
        return [(username, kills) for username, kills in result.all()]
