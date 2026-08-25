"""conversation_pins

Revision ID: e9492a1698d9
Revises: 20260806_0018
Create Date: 2026-08-15 00:16:25.338726

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e9492a1698d9'
down_revision: Union[str, None] = '20260806_0018'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('chat_conversations', sa.Column('pinned_work_keys', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('chat_conversations', 'pinned_work_keys')
