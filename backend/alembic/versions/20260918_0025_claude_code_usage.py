"""Claude Code CLI token usage: per-turn events, no cost.

Revision ID: 20260918_0025
Revises: 20260913_0024
Create Date: 2026-09-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260918_0025"
down_revision = "20260913_0024"
branch_labels = None
depends_on = None

_BIG_ZERO = sa.text("0")


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "claude_code_usage_events" not in tables:
        op.create_table(
            "claude_code_usage_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "device_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("extension_devices.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("project_name", sa.String(255), nullable=True),
            sa.Column("claude_session_id", sa.String(128), nullable=True),
            sa.Column("model", sa.String(128), nullable=False, server_default=sa.text("''")),
            sa.Column("input_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "cache_creation_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO
            ),
            sa.Column(
                "cache_read_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO
            ),
            sa.Column("output_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("total_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("message_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_claude_code_usage_events_created_at",
            "claude_code_usage_events",
            ["created_at"],
        )
        op.create_index(
            "ix_claude_code_usage_events_user_created",
            "claude_code_usage_events",
            ["user_id", "created_at"],
        )
        op.create_index(
            "ix_claude_code_usage_events_device_created",
            "claude_code_usage_events",
            ["device_id", "created_at"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "claude_code_usage_events" in tables:
        op.drop_table("claude_code_usage_events")
