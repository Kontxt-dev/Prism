"""chatgpt session records

Revision ID: 20260712_0005
Revises: 20260711_0004
Create Date: 2026-07-12

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260712_0005"
down_revision: Union[str, None] = "20260711_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chatgpt_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("external_conversation_id", sa.String(length=128), nullable=True),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column(
            "retrieved_context",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("response_summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'open'"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_method", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_chatgpt_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_chatgpt_sessions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatgpt_sessions")),
    )
    op.create_index(
        op.f("ix_chatgpt_sessions_user_id"),
        "chatgpt_sessions",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_chatgpt_sessions_project_id"),
        "chatgpt_sessions",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_chatgpt_sessions_status"),
        "chatgpt_sessions",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_chatgpt_sessions_external_conversation_id"),
        "chatgpt_sessions",
        ["external_conversation_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_chatgpt_sessions_external_conversation_id"), table_name="chatgpt_sessions")
    op.drop_index(op.f("ix_chatgpt_sessions_status"), table_name="chatgpt_sessions")
    op.drop_index(op.f("ix_chatgpt_sessions_project_id"), table_name="chatgpt_sessions")
    op.drop_index(op.f("ix_chatgpt_sessions_user_id"), table_name="chatgpt_sessions")
    op.drop_table("chatgpt_sessions")
