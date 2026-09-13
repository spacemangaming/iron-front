"""Core persisted tables (§4a). Hot-path sim state (positions, in-flight
projectiles) stays in-memory (see server/entity.py) -- only durable facts
live here.
"""
from __future__ import annotations

import datetime
import uuid

from sqlalchemy import ForeignKey, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class Player(Base):
    __tablename__ = "players"

    id: Mapped[uuid.UUID] = _uuid_pk()
    username: Mapped[str] = mapped_column(unique=True, index=True)
    email: Mapped[str] = mapped_column(unique=True, index=True)
    password_hash: Mapped[str]
    joined_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    stats: Mapped[PlayerStats | None] = relationship(
        back_populates="player", uselist=False, cascade="all, delete-orphan"
    )
    skills: Mapped[list[PlayerSkill]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )
    inventory_items: Mapped[list[InventoryItem]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )
    sessions: Mapped[list[Session]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )


class PlayerStats(Base):
    __tablename__ = "player_stats"

    player_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("players.id"), primary_key=True
    )
    kills: Mapped[int] = mapped_column(default=0)
    deaths: Mapped[int] = mapped_column(default=0)
    playtime_seconds: Mapped[int] = mapped_column(default=0)
    currency: Mapped[int] = mapped_column(default=0)
    xp: Mapped[int] = mapped_column(default=0)
    """Progression total (Phase 4.1) -- the rank ladder's input. Score-shaped
    by design: it only ever goes up, so a bad death streak can't demote
    anyone; per-game standing is what kills/deaths are for."""

    player: Mapped[Player] = relationship(back_populates="stats")


class PlayerSkill(Base):
    __tablename__ = "player_skills"

    player_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("players.id"), primary_key=True
    )
    skill_id: Mapped[str] = mapped_column(primary_key=True)
    """Content key from content/skills.json -- data, not a normalized FK
    (the same rule as inventory.item_key)."""
    level: Mapped[int] = mapped_column(default=0)
    acquired_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    player: Mapped[Player] = relationship(back_populates="skills")


class InventoryItem(Base):
    __tablename__ = "inventory"

    id: Mapped[uuid.UUID] = _uuid_pk()
    player_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("players.id"))
    item_key: Mapped[str]
    """Weapon/vehicle/cosmetic config key (§7), not a normalized FK -- content
    lives in data files, not the DB."""
    acquired_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    player: Mapped[Player] = relationship(back_populates="inventory_items")


class StaffAction(Base):
    __tablename__ = "staff_actions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    actor_player_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("players.id"))
    target_player_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("players.id"), nullable=True
    )
    action: Mapped[str]
    reason: Mapped[str]
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())


class BanMute(Base):
    __tablename__ = "bans_mutes"

    id: Mapped[uuid.UUID] = _uuid_pk()
    player_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("players.id"))
    kind: Mapped[str]  # "ban" | "mute"
    reason: Mapped[str]
    issued_by_player_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("players.id"))
    issued_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime.datetime | None] = mapped_column(nullable=True)


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    player_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("players.id"))
    started_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())
    ended_at: Mapped[datetime.datetime | None] = mapped_column(nullable=True)

    player: Mapped[Player] = relationship(back_populates="sessions")
