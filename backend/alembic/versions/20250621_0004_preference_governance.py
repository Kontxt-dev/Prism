"""preference governance: learned fields, onboarding state, audit, project overrides

Revision ID: 20250621_0004
Revises: 20250621_0003
Create Date: 2025-06-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20250621_0004"
down_revision: Union[str, None] = "20250621_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "user_preferences",
        sa.Column("learned_domain_tags", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column("user_preferences", sa.Column("learned_constraints", sa.Text(), nullable=True))
    op.add_column(
        "user_preferences",
        sa.Column("auto_learn_preferences", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "user_preferences",
        sa.Column("change_budget_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column(
        "user_preferences",
        sa.Column("onboarding_completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "user_preferences",
        sa.Column("onboarding_skipped", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("user_preferences", sa.Column("active_preset", sa.String(length=32), nullable=True))
    op.add_column(
        "user_preferences",
        sa.Column("last_learning_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "project_preferences",
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("output_style", sa.String(length=32), nullable=True),
        sa.Column("default_mode", sa.String(length=32), nullable=True),
        sa.Column("default_approval_mode", sa.String(length=16), nullable=True),
        sa.Column("change_budget_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("constraints", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_project_preferences_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", name=op.f("pk_project_preferences")),
    )

    op.create_table(
        "preference_audit_log",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("changed_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_preference_audit_log_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_preference_audit_log_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preference_audit_log")),
    )
    op.create_index(
        op.f("ix_preference_audit_log_user_id"),
        "preference_audit_log",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_preference_audit_log_user_id_created_at",
        "preference_audit_log",
        ["user_id", "created_at"],
        unique=False,
    )

    op.add_column(
        "prompt_runs",
        sa.Column("user_preferences_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("prompt_runs", "user_preferences_json")
    op.drop_index("ix_preference_audit_log_user_id_created_at", table_name="preference_audit_log")
    op.drop_index(op.f("ix_preference_audit_log_user_id"), table_name="preference_audit_log")
    op.drop_table("preference_audit_log")
    op.drop_table("project_preferences")
    op.drop_column("user_preferences", "last_learning_at")
    op.drop_column("user_preferences", "active_preset")
    op.drop_column("user_preferences", "onboarding_skipped")
    op.drop_column("user_preferences", "onboarding_completed_at")
    op.drop_column("user_preferences", "change_budget_version")
    op.drop_column("user_preferences", "auto_learn_preferences")
    op.drop_column("user_preferences", "learned_constraints")
    op.drop_column("user_preferences", "learned_domain_tags")
