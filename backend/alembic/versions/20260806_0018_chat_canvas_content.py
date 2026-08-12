"""Add canvas_content to chat_conversations for the Enhance-prompt canvas."""

from alembic import op
import sqlalchemy as sa

revision = "20260806_0018"
down_revision = "20260802_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_conversations")}
    if "canvas_content" not in columns:
        op.add_column("chat_conversations", sa.Column("canvas_content", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_conversations")}
    if "canvas_content" in columns:
        op.drop_column("chat_conversations", "canvas_content")
