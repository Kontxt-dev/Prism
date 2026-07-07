"""codebase awareness: host_root_path, profile_json, deep scan cols

Revision ID: 20260707_0007
Revises: 20260707_0006
Create Date: 2026-07-07

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260707_0007"
down_revision: Union[str, None] = "20260707_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    project_cols = {c["name"] for c in inspector.get_columns("projects")}
    file_cols = {c["name"] for c in inspector.get_columns("project_files")}

    # projects — new columns
    if "host_root_path" not in project_cols:
        op.add_column("projects", sa.Column("host_root_path", sa.Text(), nullable=True))

    if "profile_json" not in project_cols:
        op.add_column(
            "projects",
            sa.Column("profile_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )

    if "deep_scan_progress" not in project_cols:
        op.add_column("projects", sa.Column("deep_scan_progress", sa.Float(), nullable=True))

    # Widen index_status column from 16 to 32 chars
    op.alter_column("projects", "index_status", type_=sa.String(32), existing_nullable=False)

    # project_files — new columns
    if "domain" not in file_cols:
        op.add_column("project_files", sa.Column("domain", sa.String(32), nullable=True))

    if "symbols_json" not in file_cols:
        op.add_column(
            "project_files",
            sa.Column("symbols_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )

    if "embedding_point_count" not in file_cols:
        op.add_column(
            "project_files",
            sa.Column("embedding_point_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )

    if "deep_indexed" not in file_cols:
        op.add_column(
            "project_files",
            sa.Column("deep_indexed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )

    # user_connections — active_project_id for quick workspace lookup
    conn_cols = {c["name"] for c in inspector.get_columns("user_connections")}
    if "active_project_id" not in conn_cols:
        op.add_column(
            "user_connections",
            sa.Column("active_project_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        # Don't add FK here to keep migration simple; enforced at app layer


def downgrade() -> None:
    op.drop_column("user_connections", "active_project_id")
    op.drop_column("project_files", "deep_indexed")
    op.drop_column("project_files", "embedding_point_count")
    op.drop_column("project_files", "symbols_json")
    op.drop_column("project_files", "domain")
    op.drop_column("projects", "deep_scan_progress")
    op.drop_column("projects", "profile_json")
    op.drop_column("projects", "host_root_path")
