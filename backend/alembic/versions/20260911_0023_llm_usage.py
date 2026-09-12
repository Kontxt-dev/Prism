"""Per-user Gemini token usage: raw events + daily rollup.

Revision ID: 20260911_0023
Revises: 20260910_0022
Create Date: 2026-09-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260911_0023"
down_revision = "20260910_0022"
branch_labels = None
depends_on = None

_BIG_ZERO = sa.text("0")


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "llm_usage_events" not in tables:
        op.create_table(
            "llm_usage_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "operation", sa.String(64), nullable=False, server_default=sa.text("'unknown'")
            ),
            sa.Column("pool", sa.String(32), nullable=False, server_default=sa.text("'default'")),
            sa.Column(
                "provider", sa.String(32), nullable=False, server_default=sa.text("'vertex'")
            ),
            sa.Column("model", sa.String(128), nullable=False, server_default=sa.text("''")),
            sa.Column("model_version", sa.String(128), nullable=True),
            sa.Column("traffic_type", sa.String(32), nullable=True),
            sa.Column(
                "call_kind", sa.String(16), nullable=False, server_default=sa.text("'generate'")
            ),
            sa.Column("attempt", sa.Integer(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("prompt_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "cached_prompt_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO
            ),
            sa.Column("output_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("thoughts_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "tool_prompt_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO
            ),
            sa.Column("total_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("modality_json", postgresql.JSONB(), nullable=True),
            sa.Column("finish_reason", sa.String(32), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'ok'")),
            sa.Column("error_code", sa.String(64), nullable=True),
            sa.Column("latency_ms", sa.Integer(), nullable=True),
            sa.Column("ttft_ms", sa.Integer(), nullable=True),
            sa.Column(
                "usage_source", sa.String(16), nullable=False, server_default=sa.text("'reported'")
            ),
            sa.Column("cost_usd", sa.Numeric(14, 6), nullable=True),
            sa.Column("pricing_version", sa.String(32), nullable=True),
            sa.Column("vendor_response_id", sa.String(128), nullable=True),
            sa.Column("correlation_id", sa.String(128), nullable=True),
            sa.Column(
                "billing_actor", sa.String(16), nullable=False, server_default=sa.text("'user'")
            ),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_llm_usage_events_created_at", "llm_usage_events", ["created_at"])
        op.create_index(
            "ix_llm_usage_events_user_created", "llm_usage_events", ["user_id", "created_at"]
        )
        op.create_index(
            "ix_llm_usage_events_org_created", "llm_usage_events", ["org_id", "created_at"]
        )
        op.create_index(
            "ix_llm_usage_events_project_created", "llm_usage_events", ["project_id", "created_at"]
        )
        op.create_index(
            "ix_llm_usage_events_operation_created",
            "llm_usage_events",
            ["operation", "created_at"],
        )
        # Vendor response ids are unique per Vertex call — dedupes double writes
        # from a retried flush without blocking rows that have no id (errors).
        op.create_index(
            "uq_llm_usage_events_vendor_response",
            "llm_usage_events",
            ["vendor_response_id"],
            unique=True,
            postgresql_where=sa.text("vendor_response_id IS NOT NULL"),
        )

    if "llm_usage_daily" not in tables:
        op.create_table(
            "llm_usage_daily",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("day", sa.Date(), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("operation", sa.String(64), nullable=False),
            sa.Column("model_version", sa.String(128), nullable=False),
            sa.Column("traffic_type", sa.String(32), nullable=False),
            sa.Column("requests", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("errors", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("prompt_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "cached_prompt_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO
            ),
            sa.Column("output_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column("thoughts_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "tool_prompt_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO
            ),
            sa.Column("total_tokens", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "cost_usd", sa.Numeric(16, 6), nullable=False, server_default=sa.text("0")
            ),
            sa.Column("latency_ms_sum", sa.BigInteger(), nullable=False, server_default=_BIG_ZERO),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.UniqueConstraint(
                "day",
                "user_id",
                "org_id",
                "project_id",
                "operation",
                "model_version",
                "traffic_type",
                name="uq_llm_usage_daily_bucket",
            ),
        )
        op.create_index("ix_llm_usage_daily_day", "llm_usage_daily", ["day"])
        op.create_index("ix_llm_usage_daily_user_day", "llm_usage_daily", ["user_id", "day"])
        op.create_index("ix_llm_usage_daily_org_day", "llm_usage_daily", ["org_id", "day"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "llm_usage_daily" in tables:
        op.drop_table("llm_usage_daily")
    if "llm_usage_events" in tables:
        op.drop_table("llm_usage_events")
