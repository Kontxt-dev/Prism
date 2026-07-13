"""add provider column to extension_devices

Revision ID: 20260713_0007
Revises: 20260712_0006
Create Date: 2026-07-13

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260713_0007"
down_revision: Union[str, None] = "20260712_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "extension_devices",
        sa.Column("provider", sa.String(length=32), server_default=sa.text("'chatgpt'"), nullable=False),
    )
    op.create_index(
        op.f("ix_extension_devices_provider"),
        "extension_devices",
        ["provider"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_extension_devices_provider"), table_name="extension_devices")
    op.drop_column("extension_devices", "provider")
