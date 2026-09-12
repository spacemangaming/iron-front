"""player_stats.xp (Phase 4.1)

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-12

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "player_stats",
        sa.Column("xp", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("player_stats", "xp")
