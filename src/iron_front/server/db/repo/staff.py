from __future__ import annotations

import datetime
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iron_front.server.db.models import (
    Appeal,
    BanMute,
    PermissionOverride,
    Player,
    Report,
    Role,
    StaffAction,
)


class StaffRepo:
    """All staff-system persistence (Phase 5). One repo per concern area
    was getting thin; moderation reads and writes share transactions, so
    they share a repo."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def seed_roles(self, roles: list[tuple[str, str, int, list[str]]]) -> None:
        """Upsert the content catalog into the roles table (startup).
        The file wins: a changed level or permission set is the newer
        truth, and roles are only ever referenced by id."""
        for role_id, name, level, permissions in roles:
            row = await self.session.get(Role, role_id)
            if row is None:
                self.session.add(
                    Role(id=role_id, name=name, level=level, permissions=permissions)
                )
            else:
                row.name, row.level, row.permissions = name, level, permissions
        await self.session.commit()

    async def profile(self, player_id: uuid.UUID) -> tuple[str, int, list[str], set[str], set[str]]:
        """(role_id, level, role permissions, grants, revocations) -- the
        inputs to effective_permissions()."""
        player = await self.session.get(Player, player_id)
        if player is None or player.role_id is None:
            return ("player", 0, [], set(), set())
        role = await self.session.get(Role, player.role_id)
        if role is None:
            return ("player", 0, [], set(), set())
        result = await self.session.execute(
            select(PermissionOverride).where(PermissionOverride.player_id == player_id)
        )
        grants: set[str] = set()
        revocations: set[str] = set()
        for override in result.scalars():
            (grants if override.granted else revocations).add(override.permission)
        return (role.id, role.level, list(role.permissions or []), grants, revocations)

    async def set_role(self, player_id: uuid.UUID, role_id: str) -> None:
        player = await self.session.get(Player, player_id)
        if player is not None:
            player.role_id = role_id
            await self.session.commit()

    async def set_override(
        self, player_id: uuid.UUID, permission: str, granted: bool | None
    ) -> None:
        """granted True/False upserts; None deletes the override."""
        row = await self.session.get(PermissionOverride, (player_id, permission))
        if granted is None:
            if row is not None:
                await self.session.delete(row)
                await self.session.commit()
            return
        if row is None:
            self.session.add(
                PermissionOverride(player_id=player_id, permission=permission, granted=granted)
            )
        else:
            row.granted = granted
        await self.session.commit()

    async def audit(
        self,
        actor_player_id: uuid.UUID,
        action: str,
        reason: str,
        target_player_id: uuid.UUID | None = None,
    ) -> None:
        """The mandatory-reason audit log (§5.3). Callers refuse the
        action when this raises -- an unauditable mod action doesn't
        happen."""
        self.session.add(
            StaffAction(
                actor_player_id=actor_player_id,
                target_player_id=target_player_id,
                action=action,
                reason=reason,
            )
        )
        await self.session.commit()

    async def add_ban_mute(
        self,
        player_id: uuid.UUID,
        kind: str,
        reason: str,
        issued_by: uuid.UUID,
        expires_at: datetime.datetime | None,
    ) -> None:
        self.session.add(
            BanMute(
                player_id=player_id,
                kind=kind,
                reason=reason,
                issued_by_player_id=issued_by,
                expires_at=expires_at,
            )
        )
        await self.session.commit()

    async def active_ban_mute(
        self, player_id: uuid.UUID, kind: str, now: datetime.datetime
    ) -> BanMute | None:
        result = await self.session.execute(
            select(BanMute)
            .where(
                BanMute.player_id == player_id,
                BanMute.kind == kind,
            )
            .order_by(BanMute.expires_at.desc().nulls_last())
        )
        for row in result.scalars():
            if row.expires_at is None or row.expires_at > now:
                return row
        return None

    async def player_id_for_username(self, username: str) -> uuid.UUID | None:
        result = await self.session.execute(
            select(Player.id).where(Player.username == username)
        )
        return result.scalar_one_or_none()

    async def add_report(
        self, reporter: uuid.UUID, target: uuid.UUID, reason: str, context: dict
    ) -> None:
        self.session.add(
            Report(
                reporter_player_id=reporter,
                target_player_id=target,
                reason=reason,
                context=context,
            )
        )
        await self.session.commit()

    async def open_reports(self, limit: int = 20) -> list[Report]:
        result = await self.session.execute(
            select(Report)
            .where(Report.status == "open")
            .order_by(Report.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars())

    async def add_appeal(self, username: str, text: str) -> bool:
        """Rate limit (§5.7): at most 3 pending appeals per username."""
        result = await self.session.execute(
            select(Appeal).where(Appeal.username == username, Appeal.status == "pending")
        )
        if len(result.scalars().all()) >= 3:
            return False
        self.session.add(Appeal(username=username, text=text))
        await self.session.commit()
        return True

    async def pending_appeals(self, limit: int = 20) -> list[Appeal]:
        result = await self.session.execute(
            select(Appeal)
            .where(Appeal.status == "pending")
            .order_by(Appeal.created_at.asc())
            .limit(limit)
        )
        return list(result.scalars())

    async def decide_appeal(
        self,
        appeal_id: uuid.UUID,
        approve: bool,
        reviewer: uuid.UUID,
        reason: str,
    ) -> Appeal | None:
        appeal = await self.session.get(Appeal, appeal_id)
        if appeal is None or appeal.status != "pending":
            return None
        appeal.status = "approved" if approve else "denied"
        appeal.decision_reason = reason
        appeal.reviewed_by_player_id = reviewer
        await self.session.commit()
        return appeal

    async def lift_bans(self, player_id: uuid.UUID) -> int:
        """Expire every active ban (an approved appeal's effect)."""
        now = datetime.datetime.now(tz=datetime.UTC)
        active = await self.active_ban_mute(player_id, "ban", now)
        count = 0
        while active is not None:
            active.expires_at = now
            count += 1
            active = await self.active_ban_mute(player_id, "ban", now)
        if count:
            await self.session.commit()
        return count
