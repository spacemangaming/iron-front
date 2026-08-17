from __future__ import annotations

import datetime
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import Session as SessionModel


class SessionRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def start(self, player_id: uuid.UUID) -> SessionModel:
        row = SessionModel(player_id=player_id)
        self.session.add(row)
        await self.session.commit()
        return row

    async def end(self, session_id: uuid.UUID) -> None:
        row = await self.session.get(SessionModel, session_id)
        if row is not None:
            # ended_at is TIMESTAMP WITHOUT TIME ZONE (matches the other
            # server_default=now() columns) -- strip tzinfo to match.
            row.ended_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
            await self.session.commit()
