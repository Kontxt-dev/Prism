"""Add project_symbols table for fast symbol search.

Revision ID: 20260710_0009
Revises: 20260709_0008
Create Date: 2026-07-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260710_0009"
down_revision = "20260709_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    # ── project_symbols ───────────────────────────────────────────────────────
    if "project_symbols" not in tables:
        op.create_table(
            "project_symbols",
            sa.Column("id", sa.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
            sa.Column("project_id", sa.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("path", sa.Text, nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("kind", sa.String(32), nullable=False),
            sa.Column("line_start", sa.Integer, nullable=False, server_default="0"),
            sa.Column("line_end", sa.Integer, nullable=False, server_default="0"),
            sa.Column("parent", sa.String(255), nullable=True),
            sa.Column("signature", sa.Text, nullable=True),
            sa.Column("is_exported", sa.Boolean, nullable=False, server_default="false"),
            sa.Column("content_hash", sa.String(64), nullable=True),
        )
        op.create_index("ix_project_symbols_project_id", "project_symbols", ["project_id"])
        op.create_index("ix_project_symbols_project_name", "project_symbols", ["project_id", "name"])
        op.create_index("ix_project_symbols_project_path", "project_symbols", ["project_id", "path"])
        op.create_unique_constraint(
            "uq_project_symbols_project_path_name_kind",
            "project_symbols",
            ["project_id", "path", "name", "kind"],
        )


def downgrade() -> None:
    op.drop_table("project_symbols")
