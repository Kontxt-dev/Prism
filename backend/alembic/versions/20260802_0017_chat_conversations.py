"""Add chat_conversations and chat_messages tables for first-party chat UI."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260802_0017"
down_revision = "20260724_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "chat_conversations" not in tables:
        op.create_table(
            "chat_conversations",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("mode", sa.String(16), server_default=sa.text("'chat'"), nullable=False),
            sa.Column("title", sa.String(200), nullable=True),
        )
        op.create_index("ix_chat_conversations_user_id", "chat_conversations", ["user_id"])
        op.create_index("ix_chat_conversations_project_id", "chat_conversations", ["project_id"])
        op.create_index("ix_chat_conversations_mode", "chat_conversations", ["mode"])

    tables = set(sa.inspect(bind).get_table_names())
    if "chat_messages" not in tables:
        op.create_table(
            "chat_messages",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column(
                "conversation_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(16), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("retrieved_context", postgresql.JSONB(), nullable=True),
        )
        op.create_index("ix_chat_messages_conversation_id", "chat_messages", ["conversation_id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "chat_messages" in tables:
        op.drop_index("ix_chat_messages_conversation_id", table_name="chat_messages")
        op.drop_table("chat_messages")
    tables = set(sa.inspect(bind).get_table_names())
    if "chat_conversations" in tables:
        op.drop_index("ix_chat_conversations_mode", table_name="chat_conversations")
        op.drop_index("ix_chat_conversations_project_id", table_name="chat_conversations")
        op.drop_index("ix_chat_conversations_user_id", table_name="chat_conversations")
        op.drop_table("chat_conversations")
