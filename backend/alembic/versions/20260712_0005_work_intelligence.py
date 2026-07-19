"""work intelligence schema

Revision ID: 20260712_0005
Revises: 20260711_0004
Create Date: 2026-07-12

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260712_0005"
down_revision: Union[str, None] = "20260711_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_bindings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("external_workspace_id", sa.String(length=128), nullable=False),
        sa.Column("external_resource_id", sa.String(length=128), nullable=False),
        sa.Column("external_meta_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("sync_cursor", sa.Text(), nullable=True),
        sa.Column("sync_status", sa.String(length=32), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("entity_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_bindings_project_id", "project_bindings", ["project_id"])
    op.create_index("ix_project_bindings_user_id", "project_bindings", ["user_id"])
    op.create_index("ix_project_bindings_provider", "project_bindings", ["provider"])
    op.create_index(
        "ix_project_bindings_project_provider_resource",
        "project_bindings",
        ["project_id", "provider", "external_resource_id"],
        unique=True,
    )

    op.create_table(
        "work_entities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("binding_id", sa.UUID(), nullable=True),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("body_raw", sa.Text(), nullable=True),
        sa.Column("body_derived_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=True),
        sa.Column("external_url", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("permission_snapshot_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tombstoned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["binding_id"], ["project_bindings.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_work_entities_project_id", "work_entities", ["project_id"])
    op.create_index("ix_work_entities_binding_id", "work_entities", ["binding_id"])
    op.create_index("ix_work_entities_entity_type", "work_entities", ["entity_type"])
    op.create_index("ix_work_entities_provider", "work_entities", ["provider"])
    op.create_index(
        "ix_work_entities_project_provider_external",
        "work_entities",
        ["project_id", "provider", "external_id"],
        unique=True,
    )

    op.create_table(
        "work_relations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("from_entity_id", sa.UUID(), nullable=False),
        sa.Column("to_entity_id", sa.UUID(), nullable=False),
        sa.Column("relation_type", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), server_default=sa.text("1.0"), nullable=False),
        sa.Column("source", sa.String(length=32), server_default=sa.text("'explicit'"), nullable=False),
        sa.Column("evidence_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["from_entity_id"], ["work_entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["to_entity_id"], ["work_entities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_work_relations_project_id", "work_relations", ["project_id"])
    op.create_index("ix_work_relations_from_entity_id", "work_relations", ["from_entity_id"])
    op.create_index("ix_work_relations_to_entity_id", "work_relations", ["to_entity_id"])

    op.create_table(
        "context_relations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("from_entity_id", sa.UUID(), nullable=False),
        sa.Column("to_target_type", sa.String(length=32), nullable=False),
        sa.Column("to_target_id", sa.String(length=255), nullable=False),
        sa.Column("relation_type", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), server_default=sa.text("0.5"), nullable=False),
        sa.Column("source", sa.String(length=32), server_default=sa.text("'inferred'"), nullable=False),
        sa.Column("evidence_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_confirmed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("user_rejected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["from_entity_id"], ["work_entities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_context_relations_project_id", "context_relations", ["project_id"])
    op.create_index("ix_context_relations_from_entity_id", "context_relations", ["from_entity_id"])

    op.create_table(
        "entity_timeline",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["entity_id"], ["work_entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_entity_timeline_entity_id", "entity_timeline", ["entity_id"])
    op.create_index("ix_entity_timeline_project_id", "entity_timeline", ["project_id"])

    op.create_table(
        "sync_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("binding_id", sa.UUID(), nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("cursor", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["binding_id"], ["project_bindings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sync_jobs_binding_id", "sync_jobs", ["binding_id"])


def downgrade() -> None:
    op.drop_index("ix_sync_jobs_binding_id", table_name="sync_jobs")
    op.drop_table("sync_jobs")
    op.drop_index("ix_entity_timeline_project_id", table_name="entity_timeline")
    op.drop_index("ix_entity_timeline_entity_id", table_name="entity_timeline")
    op.drop_table("entity_timeline")
    op.drop_index("ix_context_relations_from_entity_id", table_name="context_relations")
    op.drop_index("ix_context_relations_project_id", table_name="context_relations")
    op.drop_table("context_relations")
    op.drop_index("ix_work_relations_to_entity_id", table_name="work_relations")
    op.drop_index("ix_work_relations_from_entity_id", table_name="work_relations")
    op.drop_index("ix_work_relations_project_id", table_name="work_relations")
    op.drop_table("work_relations")
    op.drop_index("ix_work_entities_project_provider_external", table_name="work_entities")
    op.drop_index("ix_work_entities_provider", table_name="work_entities")
    op.drop_index("ix_work_entities_entity_type", table_name="work_entities")
    op.drop_index("ix_work_entities_binding_id", table_name="work_entities")
    op.drop_index("ix_work_entities_project_id", table_name="work_entities")
    op.drop_table("work_entities")
    op.drop_index("ix_project_bindings_project_provider_resource", table_name="project_bindings")
    op.drop_index("ix_project_bindings_provider", table_name="project_bindings")
    op.drop_index("ix_project_bindings_user_id", table_name="project_bindings")
    op.drop_index("ix_project_bindings_project_id", table_name="project_bindings")
    op.drop_table("project_bindings")
