"""Add canvas_history to chat_conversations for enhance-prompt revision history."""

from alembic import op
import sqlalchemy as sa

revision = "20260826_0021"
down_revision = "20260823_0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_conversations")}
    if "canvas_history" not in columns:
        op.add_column(
            "chat_conversations", sa.Column("canvas_history", sa.JSON(), nullable=True)
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_conversations")}
    if "canvas_history" in columns:
        op.drop_column("chat_conversations", "canvas_history")
