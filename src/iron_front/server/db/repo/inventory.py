from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import InventoryItem


class InventoryRepo:
    """The long-modelled, never-queried `inventory` table finally gets a
    job (Phase 4.5): weapon attachments. Rows are one string key each --
    "<attachment_id>@<weapon_id>" for attachment pairings -- because the
    items live in content files, not the DB (the same rule as
    inventory.item_key's docstring)."""

    ATTACHMENT_SEPARATOR = "@"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def keys_for(self, player_id: uuid.UUID) -> set[str]:
        result = await self.session.execute(
            select(InventoryItem.item_key).where(InventoryItem.player_id == player_id)
        )
        return {key for (key,) in result.all()}

    async def add(self, player_id: uuid.UUID, item_key: str) -> None:
        exists = await self.session.execute(
            select(InventoryItem.id).where(
                InventoryItem.player_id == player_id, InventoryItem.item_key == item_key
            )
        )
        if exists.scalar_one_or_none() is not None:
            return
        self.session.add(InventoryItem(player_id=player_id, item_key=item_key))
        await self.session.commit()

    async def remove(self, player_id: uuid.UUID, item_key: str) -> None:
        await self.session.execute(
            delete(InventoryItem).where(
                InventoryItem.player_id == player_id, InventoryItem.item_key == item_key
            )
        )
        await self.session.commit()
