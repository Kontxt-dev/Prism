"""add provider column to chatgpt_sessions

Revision ID: 20260713_0008
Revises: 20260713_0007
Create Date: 2026-07-13

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260713_0008"
down_revision: Union[str, None] = "20260713_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chatgpt_sessions",
        sa.Column("provider", sa.String(length=32), server_default=sa.text("'chatgpt'"), nullable=False),
    )
    op.create_index(
        op.f("ix_chatgpt_sessions_provider"),
        "chatgpt_sessions",
        ["provider"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_chatgpt_sessions_provider"), table_name="chatgpt_sessions")
    op.drop_column("chatgpt_sessions", "provider")
