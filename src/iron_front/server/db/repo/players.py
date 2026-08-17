"""Registration + login path (Phase 0.5, IMPLEMENTATION_PLAN.md immediate next action 3)."""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import Player, PlayerStats

_hasher = PasswordHasher()


class UsernameTakenError(Exception):
    pass


class PlayerRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, username: str, email: str, password: str) -> Player:
        if await self.get_by_username(username) is not None:
            raise UsernameTakenError(username)

        player = Player(
            username=username, email=email, password_hash=_hasher.hash(password)
        )
        self.session.add(player)
        await self.session.flush()
        self.session.add(PlayerStats(player_id=player.id))
        await self.session.commit()
        return player

    async def get_by_username(self, username: str) -> Player | None:
        result = await self.session.execute(select(Player).where(Player.username == username))
        return result.scalar_one_or_none()

    async def authenticate(self, username: str, password: str) -> Player | None:
        player = await self.get_by_username(username)
        if player is None:
            return None
        try:
            _hasher.verify(player.password_hash, password)
        except VerifyMismatchError:
            return None
        return player
