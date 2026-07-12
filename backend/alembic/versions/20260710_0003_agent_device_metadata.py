"""agent device metadata

Revision ID: 20260710_0003
Revises: 20260710_0002
Create Date: 2026-07-10

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260710_0003"
down_revision: Union[str, None] = "20260710_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agent_devices", sa.Column("hostname", sa.String(length=255), nullable=True))
    op.add_column("agent_devices", sa.Column("agent_version", sa.String(length=32), nullable=True))
    op.add_column(
        "agent_devices",
        sa.Column("system_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "agent_devices",
        sa.Column("repos_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("projects", sa.Column("device_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_projects_device_id_agent_devices"),
        "projects",
        "agent_devices",
        ["device_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_projects_device_id"), "projects", ["device_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_projects_device_id"), table_name="projects")
    op.drop_constraint(op.f("fk_projects_device_id_agent_devices"), "projects", type_="foreignkey")
    op.drop_column("projects", "device_id")
    op.drop_column("agent_devices", "repos_json")
    op.drop_column("agent_devices", "system_json")
    op.drop_column("agent_devices", "agent_version")
    op.drop_column("agent_devices", "hostname")
