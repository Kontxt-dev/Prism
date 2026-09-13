"""Project eval runs, findings, and team-report triage.

Revision ID: 20260913_0024
Revises: 20260911_0023
Create Date: 2026-09-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260913_0024"
down_revision = "20260911_0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_eval_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("overlay_project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("index_generation", sa.Integer(), nullable=True),
        sa.Column("overlay_merkle", sa.String(64), nullable=True),
        sa.Column("base_ref", sa.String(255), nullable=True),
        sa.Column("head_ref", sa.String(255), nullable=True),
        sa.Column("changed_paths", postgresql.JSONB(), nullable=True),
        sa.Column("shapes", postgresql.JSONB(), nullable=True),
        sa.Column("path_prefixes", postgresql.JSONB(), nullable=True),
        sa.Column("progress", postgresql.JSONB(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("summary", postgresql.JSONB(), nullable=True),
        sa.Column("correlation_id", sa.String(128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["overlay_project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_project_eval_runs_project_created",
        "project_eval_runs",
        ["project_id", "created_at"],
    )
    op.create_index(
        "ix_project_eval_runs_creator_scope",
        "project_eval_runs",
        ["created_by", "project_id", "scope", "created_at"],
    )
    op.create_index("ix_project_eval_runs_org_id", "project_eval_runs", ["org_id"])
    op.create_index("ix_project_eval_runs_created_by", "project_eval_runs", ["created_by"])

    op.create_table(
        "project_eval_findings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("area", sa.String(32), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("shape", sa.String(32), nullable=True),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("candidate_kind", sa.String(32), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        sa.Column("how_to_verify", sa.Text(), nullable=False),
        sa.Column("live_source", sa.String(32), nullable=True),
        sa.Column("regression", sa.String(16), nullable=True),
        sa.Column("triage_status", sa.String(32), nullable=False, server_default=sa.text("'open'")),
        sa.Column("signal", sa.String(32), nullable=True),
        sa.Column("chat_conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("enhance_conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["project_eval_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["chat_conversation_id"], ["chat_conversations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["enhance_conversation_id"], ["chat_conversations.id"], ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_project_eval_findings_run_sev",
        "project_eval_findings",
        ["run_id", "severity", "id"],
    )
    op.create_index("ix_project_eval_findings_fingerprint", "project_eval_findings", ["fingerprint"])
    op.create_index("ix_project_eval_findings_run_area", "project_eval_findings", ["run_id", "area"])

    op.create_table(
        "project_eval_triage",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'open'")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("project_id", "fingerprint", name="pk_project_eval_triage"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
    )


def downgrade() -> None:
    op.drop_table("project_eval_triage")
    op.drop_table("project_eval_findings")
    op.drop_table("project_eval_runs")
