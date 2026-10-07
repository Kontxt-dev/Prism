"""Add live sync progress fields to project_bindings.

Revision ID: 20260913_0024
Revises: 20260911_0023
Create Date: 2026-09-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260913_0024"
down_revision = "20260911_0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_bindings",
        sa.Column("sync_stage", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "project_bindings",
        sa.Column("sync_progress_completed", sa.Integer(), nullable=True),
    )
    op.add_column(
        "project_bindings",
        sa.Column("sync_progress_total", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("project_bindings", "sync_progress_total")
    op.drop_column("project_bindings", "sync_progress_completed")
    op.drop_column("project_bindings", "sync_stage")
