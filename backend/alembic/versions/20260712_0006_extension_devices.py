"""extension devices for browser extension pairing

Revision ID: 20260712_0006
Revises: 20260712_0005
Create Date: 2026-07-12

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260712_0006"
down_revision: Union[str, None] = "20260712_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "extension_devices",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("token_hash", sa.String(length=255), nullable=False),
        sa.Column("token_prefix", sa.String(length=12), nullable=False),
        sa.Column("browser", sa.String(length=32), nullable=True),
        sa.Column("extension_version", sa.String(length=32), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_project_id", sa.UUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_extension_devices_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["last_project_id"],
            ["projects.id"],
            name=op.f("fk_extension_devices_last_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extension_devices")),
    )
    op.create_index(
        op.f("ix_extension_devices_token_prefix"),
        "extension_devices",
        ["token_prefix"],
        unique=False,
    )
    op.create_index(
        op.f("ix_extension_devices_user_id"),
        "extension_devices",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_extension_devices_user_id"), table_name="extension_devices")
    op.drop_index(op.f("ix_extension_devices_token_prefix"), table_name="extension_devices")
    op.drop_table("extension_devices")
