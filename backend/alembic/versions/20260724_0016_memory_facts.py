"""Add memory_facts table for cross-tool durable facts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260724_0016"
down_revision = "20260717_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "memory_facts" in tables:
        return
    op.create_table(
        "memory_facts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("chatbot_sessions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider", sa.String(32), server_default=sa.text("'chatgpt'"), nullable=False),
        sa.Column("fact_text", sa.Text(), nullable=False),
        sa.Column("file_path", sa.String(1024), nullable=True),
        sa.Column("symbol_name", sa.String(512), nullable=True),
        sa.Column("status", sa.String(16), server_default=sa.text("'active'"), nullable=False),
        sa.Column("valid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("importance", sa.String(16), server_default=sa.text("'normal'"), nullable=False),
    )
    op.create_index("ix_memory_facts_user_id", "memory_facts", ["user_id"])
    op.create_index("ix_memory_facts_project_id", "memory_facts", ["project_id"])
    op.create_index("ix_memory_facts_session_id", "memory_facts", ["session_id"])
    op.create_index("ix_memory_facts_provider", "memory_facts", ["provider"])
    op.create_index("ix_memory_facts_status", "memory_facts", ["status"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "memory_facts" not in tables:
        return
    op.drop_index("ix_memory_facts_status", table_name="memory_facts")
    op.drop_index("ix_memory_facts_provider", table_name="memory_facts")
    op.drop_index("ix_memory_facts_session_id", table_name="memory_facts")
    op.drop_index("ix_memory_facts_project_id", table_name="memory_facts")
    op.drop_index("ix_memory_facts_user_id", table_name="memory_facts")
    op.drop_table("memory_facts")
