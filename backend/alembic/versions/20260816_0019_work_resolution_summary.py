"""Add resolution_summary to work_entities (idempotent).

Revision ID: 20260816_0019
Revises: e9492a1698d9
Create Date: 2026-08-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260816_0019"
down_revision = "e9492a1698d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c["name"] for c in inspector.get_columns("work_entities")}
    if "resolution_summary" not in columns:
        op.add_column(
            "work_entities",
            sa.Column("resolution_summary", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c["name"] for c in inspector.get_columns("work_entities")}
    if "resolution_summary" in columns:
        op.drop_column("work_entities", "resolution_summary")
