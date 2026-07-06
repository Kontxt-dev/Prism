"""pairing codes + project registry enhancements

Revision ID: 20260707_0006
Revises: 20250621_0005
Create Date: 2026-07-07

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260707_0006"
down_revision: Union[str, None] = "20250621_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── pairing_codes ─────────────────────────────────────────────────────────
    op.create_table(
        "pairing_codes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("connector_slug", sa.String(length=64), nullable=False, server_default="cursor"),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("device_token", sa.String(length=128), nullable=True),
        sa.Column("used", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pairing_codes_code", "pairing_codes", ["code"], unique=True)
    op.create_index("ix_pairing_codes_user_id", "pairing_codes", ["user_id"])

    # ── projects — add source column if not present ───────────────────────────
    # (the initial migration may not have included source/index_status)
    # Use try/except-style via server_default in case column already exists
    # We use op.add_column only if columns are missing (idempotent guard)
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    project_cols = {c["name"] for c in inspector.get_columns("projects")}

    if "source" not in project_cols:
        op.add_column("projects", sa.Column("source", sa.String(length=16), nullable=False, server_default="manual"))

    if "index_status" not in project_cols:
        op.add_column("projects", sa.Column("index_status", sa.String(length=16), nullable=False, server_default="pending"))

    if "index_error" not in project_cols:
        op.add_column("projects", sa.Column("index_error", sa.Text(), nullable=True))

    if "file_count" not in project_cols:
        op.add_column("projects", sa.Column("file_count", sa.Integer(), nullable=False, server_default=sa.text("0")))

    if "last_synced_at" not in project_cols:
        op.add_column("projects", sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True))

    # ── project_files — add symbol_count, summary, embedding_id if missing ───
    file_cols = {c["name"] for c in inspector.get_columns("project_files")}

    if "language" not in file_cols:
        op.add_column("project_files", sa.Column("language", sa.String(length=32), nullable=True))

    if "summary" not in file_cols:
        op.add_column("project_files", sa.Column("summary", sa.Text(), nullable=True))

    if "content_hash" not in file_cols:
        op.add_column("project_files", sa.Column("content_hash", sa.String(length=64), nullable=True))

    if "embedding_id" not in file_cols:
        op.add_column("project_files", sa.Column("embedding_id", sa.String(length=128), nullable=True))

    if "symbol_count" not in file_cols:
        op.add_column("project_files", sa.Column("symbol_count", sa.Integer(), nullable=True))

    if "last_indexed_at" not in file_cols:
        op.add_column("project_files", sa.Column("last_indexed_at", sa.DateTime(timezone=True), nullable=True))

    # ── project_events — add payload_json if missing ──────────────────────────
    event_cols = {c["name"] for c in inspector.get_columns("project_events")}

    if "payload_json" not in event_cols:
        op.add_column(
            "project_events",
            sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )


def downgrade() -> None:
    op.drop_index("ix_pairing_codes_user_id", table_name="pairing_codes")
    op.drop_index("ix_pairing_codes_code", table_name="pairing_codes")
    op.drop_table("pairing_codes")
