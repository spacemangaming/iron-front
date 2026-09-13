"""Staff system tables (Phase 5.1)

Revision ID: 0004
Revises: 0003
Create Date: 2026-09-13

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "roles",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("level", sa.Integer(), server_default="0", nullable=False),
        sa.Column("permissions", JSONB(), nullable=False, server_default="[]"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.add_column("players", sa.Column("role_id", sa.String(), sa.ForeignKey("roles.id"), nullable=True))
    op.create_table(
        "permission_overrides",
        sa.Column(
            "player_id", UUID(as_uuid=True), sa.ForeignKey("players.id"), nullable=False
        ),
        sa.Column("permission", sa.String(), nullable=False),
        sa.Column("granted", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("player_id", "permission"),
    )
    op.create_table(
        "reports",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "reporter_player_id", UUID(as_uuid=True), sa.ForeignKey("players.id"), nullable=False
        ),
        sa.Column(
            "target_player_id", UUID(as_uuid=True), sa.ForeignKey("players.id"), nullable=False
        ),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("context", JSONB(), server_default="{}", nullable=False),
        sa.Column("status", sa.String(), server_default="open", nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "appeals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("username", sa.String(), nullable=False, index=True),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column("decision_reason", sa.String(), nullable=True),
        sa.Column(
            "reviewed_by_player_id", UUID(as_uuid=True), sa.ForeignKey("players.id"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("appeals")
    op.drop_table("reports")
    op.drop_table("permission_overrides")
    op.drop_column("players", "role_id")
    op.drop_table("roles")
