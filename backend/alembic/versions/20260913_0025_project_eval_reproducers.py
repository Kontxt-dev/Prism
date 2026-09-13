"""Eval fuzz/race reproducers.

Revision ID: 20260913_0025
Revises: 20260913_0024
Create Date: 2026-09-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260913_0025"
down_revision = "20260913_0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_eval_reproducers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("live_source", sa.String(32), nullable=False),
        sa.Column("blob", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "project_id",
            "input_sha256",
            "live_source",
            name="uq_project_eval_reproducers_sha",
        ),
    )
    op.create_index(
        "ix_project_eval_reproducers_project_id",
        "project_eval_reproducers",
        ["project_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_eval_reproducers_project_id", table_name="project_eval_reproducers")
    op.drop_table("project_eval_reproducers")
