"""github oauth and hybrid project fields

Revision ID: 20260711_0004
Revises: 20260710_0003
Create Date: 2026-07-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260711_0004"
down_revision: Union[str, None] = "20260710_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "oauth_connections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("access_token_enc", sa.Text(), nullable=False),
        sa.Column("refresh_token_enc", sa.Text(), nullable=True),
        sa.Column("scopes", sa.Text(), nullable=True),
        sa.Column("external_login", sa.String(length=255), nullable=True),
        sa.Column("external_user_id", sa.String(length=64), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_oauth_connections_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oauth_connections")),
    )
    op.create_index(
        op.f("ix_oauth_connections_provider"),
        "oauth_connections",
        ["provider"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth_connections_user_id"),
        "oauth_connections",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_oauth_connections_user_provider",
        "oauth_connections",
        ["user_id", "provider"],
        unique=True,
    )

    op.add_column("projects", sa.Column("github_repo_full_name", sa.String(length=255), nullable=True))
    op.add_column("projects", sa.Column("github_default_branch", sa.String(length=120), nullable=True))
    op.add_column("projects", sa.Column("github_remote_url", sa.Text(), nullable=True))
    op.add_column(
        "projects",
        sa.Column("index_mode", sa.String(length=32), server_default=sa.text("'agent_only'"), nullable=False),
    )
    op.add_column("projects", sa.Column("remote_head_sha", sa.String(length=64), nullable=True))
    op.add_column(
        "projects",
        sa.Column("local_ahead_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        op.f("ix_projects_github_repo_full_name"),
        "projects",
        ["github_repo_full_name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_projects_github_repo_full_name"), table_name="projects")
    op.drop_column("projects", "local_ahead_count")
    op.drop_column("projects", "remote_head_sha")
    op.drop_column("projects", "index_mode")
    op.drop_column("projects", "github_remote_url")
    op.drop_column("projects", "github_default_branch")
    op.drop_column("projects", "github_repo_full_name")
    op.drop_index("ix_oauth_connections_user_provider", table_name="oauth_connections")
    op.drop_index(op.f("ix_oauth_connections_user_id"), table_name="oauth_connections")
    op.drop_index(op.f("ix_oauth_connections_provider"), table_name="oauth_connections")
    op.drop_table("oauth_connections")
