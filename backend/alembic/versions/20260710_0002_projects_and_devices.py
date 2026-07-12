"""projects and agent devices

Revision ID: 20260710_0002
Revises: 20260710_0001
Create Date: 2026-07-10

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260710_0002"
down_revision: Union[str, None] = "20260710_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("host_root_path", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=32), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("index_status", sa.String(length=32), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("index_error", sa.Text(), nullable=True),
        sa.Column("merkle_root", sa.String(length=64), nullable=True),
        sa.Column("index_generation", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("file_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("symbol_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("stack_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_projects_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_projects")),
    )
    op.create_index(op.f("ix_projects_user_id"), "projects", ["user_id"], unique=False)

    op.create_table(
        "agent_devices",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("token_hash", sa.String(length=255), nullable=False),
        sa.Column("token_prefix", sa.String(length=12), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_project_id", sa.UUID(), nullable=True),
        sa.Column("host_info", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_agent_devices_user_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["last_project_id"],
            ["projects.id"],
            name=op.f("fk_agent_devices_last_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_devices")),
    )
    op.create_index(op.f("ix_agent_devices_token_prefix"), "agent_devices", ["token_prefix"], unique=False)
    op.create_index(op.f("ix_agent_devices_user_id"), "agent_devices", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_agent_devices_user_id"), table_name="agent_devices")
    op.drop_index(op.f("ix_agent_devices_token_prefix"), table_name="agent_devices")
    op.drop_table("agent_devices")
    op.drop_index(op.f("ix_projects_user_id"), table_name="projects")
    op.drop_table("projects")
