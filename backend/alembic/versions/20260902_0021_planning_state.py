"""Add planning_state JSONB to chat_conversations for Feature Compass.

Revision ID: 20260902_0021
Revises: 20260823_0020
Create Date: 2026-09-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260902_0021"
down_revision = "20260823_0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_conversations")}
    if "planning_state" not in columns:
        op.add_column(
            "chat_conversations",
            sa.Column("planning_state", postgresql.JSONB(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_conversations")}
    if "planning_state" in columns:
        op.drop_column("chat_conversations", "planning_state")
