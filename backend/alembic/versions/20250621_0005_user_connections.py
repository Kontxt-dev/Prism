"""user connections

Revision ID: 20250621_0005
Revises: 20250621_0004
Create Date: 2025-06-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20250621_0005"
down_revision: Union[str, None] = "20250621_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_connections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("connector_slug", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="disconnected", nullable=False),
        sa.Column("device_token", sa.String(length=128), nullable=True),
        sa.Column("device_name", sa.String(length=255), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_user_connections_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_connections")),
        sa.UniqueConstraint("user_id", "connector_slug", name=op.f("uq_user_connections_user_slug")),
    )
    op.create_index(op.f("ix_user_connections_user_id"), "user_connections", ["user_id"], unique=False)
    op.create_index(op.f("ix_user_connections_device_token"), "user_connections", ["device_token"], unique=False)
    op.create_index("ix_user_connections_user_id_status", "user_connections", ["user_id", "status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_user_connections_user_id_status", table_name="user_connections")
    op.drop_index(op.f("ix_user_connections_device_token"), table_name="user_connections")
    op.drop_index(op.f("ix_user_connections_user_id"), table_name="user_connections")
    op.drop_table("user_connections")
