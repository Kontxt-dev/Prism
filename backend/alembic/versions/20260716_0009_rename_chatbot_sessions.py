"""rename chatgpt_sessions table to chatbot_sessions (provider-neutral)

Revision ID: 20260716_0009
Revises: 20260713_0008
Create Date: 2026-07-16

"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260716_0009"
down_revision: Union[str, None] = "20260713_0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.rename_table("chatgpt_sessions", "chatbot_sessions")

    op.execute("ALTER TABLE chatbot_sessions RENAME CONSTRAINT pk_chatgpt_sessions TO pk_chatbot_sessions")
    op.execute(
        "ALTER TABLE chatbot_sessions RENAME CONSTRAINT fk_chatgpt_sessions_user_id_users "
        "TO fk_chatbot_sessions_user_id_users"
    )
    op.execute(
        "ALTER TABLE chatbot_sessions RENAME CONSTRAINT fk_chatgpt_sessions_project_id_projects "
        "TO fk_chatbot_sessions_project_id_projects"
    )

    op.execute("ALTER INDEX ix_chatgpt_sessions_user_id RENAME TO ix_chatbot_sessions_user_id")
    op.execute("ALTER INDEX ix_chatgpt_sessions_project_id RENAME TO ix_chatbot_sessions_project_id")
    op.execute("ALTER INDEX ix_chatgpt_sessions_status RENAME TO ix_chatbot_sessions_status")
    op.execute(
        "ALTER INDEX ix_chatgpt_sessions_external_conversation_id "
        "RENAME TO ix_chatbot_sessions_external_conversation_id"
    )
    op.execute("ALTER INDEX ix_chatgpt_sessions_provider RENAME TO ix_chatbot_sessions_provider")


def downgrade() -> None:
    op.execute("ALTER INDEX ix_chatbot_sessions_provider RENAME TO ix_chatgpt_sessions_provider")
    op.execute(
        "ALTER INDEX ix_chatbot_sessions_external_conversation_id "
        "RENAME TO ix_chatgpt_sessions_external_conversation_id"
    )
    op.execute("ALTER INDEX ix_chatbot_sessions_status RENAME TO ix_chatgpt_sessions_status")
    op.execute("ALTER INDEX ix_chatbot_sessions_project_id RENAME TO ix_chatgpt_sessions_project_id")
    op.execute("ALTER INDEX ix_chatbot_sessions_user_id RENAME TO ix_chatgpt_sessions_user_id")

    op.execute(
        "ALTER TABLE chatbot_sessions RENAME CONSTRAINT fk_chatbot_sessions_project_id_projects "
        "TO fk_chatgpt_sessions_project_id_projects"
    )
    op.execute(
        "ALTER TABLE chatbot_sessions RENAME CONSTRAINT fk_chatbot_sessions_user_id_users "
        "TO fk_chatgpt_sessions_user_id_users"
    )
    op.execute("ALTER TABLE chatbot_sessions RENAME CONSTRAINT pk_chatbot_sessions TO pk_chatgpt_sessions")

    op.rename_table("chatbot_sessions", "chatgpt_sessions")
