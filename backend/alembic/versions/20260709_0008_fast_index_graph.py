"""fast index graph: imports_json on files, project_edges table

Revision ID: 20260709_0008
Revises: 20260707_0007
Create Date: 2026-07-09

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260709_0008"
down_revision: Union[str, None] = "20260707_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE project_files ADD COLUMN IF NOT EXISTS imports_json JSONB")

    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()
    if "project_edges" not in tables:
        op.create_table(
            "project_edges",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("from_path", sa.Text(), nullable=False),
            sa.Column("to_path", sa.Text(), nullable=False),
            sa.Column("edge_type", sa.String(32), nullable=False, server_default="import"),
            sa.Column("symbol", sa.String(255), nullable=True),
            sa.Column("line", sa.Integer(), nullable=True),
            sa.UniqueConstraint(
                "project_id",
                "from_path",
                "to_path",
                "edge_type",
                "symbol",
                name="uq_project_edges_unique",
            ),
        )
        op.create_index("ix_project_edges_project_id", "project_edges", ["project_id"])
        op.create_index(
            "ix_project_edges_project_id_to_path",
            "project_edges",
            ["project_id", "to_path"],
        )


def downgrade() -> None:
    op.drop_table("project_edges")
    op.execute("ALTER TABLE project_files DROP COLUMN IF EXISTS imports_json")
