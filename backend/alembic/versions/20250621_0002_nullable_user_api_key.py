"""nullable user api key until key issuance (F01.2)

Revision ID: 20250621_0002
Revises: 20250621_0001
Create Date: 2025-06-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20250621_0002"
down_revision: Union[str, None] = "20250621_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("users", "api_key_hash", existing_type=sa.String(length=255), nullable=True)
    op.alter_column("users", "api_key_prefix", existing_type=sa.String(length=12), nullable=True)


def downgrade() -> None:
    op.alter_column("users", "api_key_prefix", existing_type=sa.String(length=12), nullable=False)
    op.alter_column("users", "api_key_hash", existing_type=sa.String(length=255), nullable=False)
