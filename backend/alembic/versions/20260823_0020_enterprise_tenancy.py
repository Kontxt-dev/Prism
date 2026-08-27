"""Enterprise tenancy tables (organizations, grants, audit).

Revision ID: 20260823_0020
Revises: 20260816_0019
Create Date: 2026-08-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260823_0020"
down_revision = "20260816_0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "organizations" not in tables:
        op.create_table(
            "organizations",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
        )

    if "organization_memberships" not in tables:
        op.create_table(
            "organization_memberships",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column(
                "role",
                sa.String(length=32),
                server_default=sa.text("'read'"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["organization_id"],
                ["organizations.id"],
                name=op.f("fk_organization_memberships_organization_id_organizations"),
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                name=op.f("fk_organization_memberships_user_id_users"),
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_organization_memberships")),
        )
        op.create_index(
            op.f("ix_organization_memberships_organization_id"),
            "organization_memberships",
            ["organization_id"],
            unique=False,
        )
        op.create_index(
            op.f("ix_organization_memberships_user_id"),
            "organization_memberships",
            ["user_id"],
            unique=False,
        )

    if "repository_grants" not in tables:
        op.create_table(
            "repository_grants",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("repository_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("principal_id", sa.String(length=128), nullable=False),
            sa.Column(
                "principal_kind",
                sa.String(length=32),
                server_default=sa.text("'user'"),
                nullable=False,
            ),
            sa.Column(
                "role",
                sa.String(length=32),
                server_default=sa.text("'read'"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["organization_id"],
                ["organizations.id"],
                name=op.f("fk_repository_grants_organization_id_organizations"),
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_repository_grants")),
        )
        op.create_index(
            op.f("ix_repository_grants_organization_id"),
            "repository_grants",
            ["organization_id"],
            unique=False,
        )
        op.create_index(
            op.f("ix_repository_grants_repository_id"),
            "repository_grants",
            ["repository_id"],
            unique=False,
        )
        op.create_index(
            op.f("ix_repository_grants_principal_id"),
            "repository_grants",
            ["principal_id"],
            unique=False,
        )

    if "audit_events" not in tables:
        op.create_table(
            "audit_events",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("action", sa.String(length=128), nullable=False),
            sa.Column("resource_type", sa.String(length=64), nullable=False),
            sa.Column("resource_id", sa.String(length=255), nullable=False),
            sa.Column(
                "policy_version",
                sa.String(length=32),
                server_default=sa.text("'v1'"),
                nullable=False,
            ),
            sa.Column("correlation_id", sa.String(length=128), nullable=True),
            sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
        )
        op.create_index(
            op.f("ix_audit_events_actor_user_id"),
            "audit_events",
            ["actor_user_id"],
            unique=False,
        )
        op.create_index(
            op.f("ix_audit_events_tenant_id"),
            "audit_events",
            ["tenant_id"],
            unique=False,
        )
        op.create_index(
            op.f("ix_audit_events_correlation_id"),
            "audit_events",
            ["correlation_id"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "audit_events" in tables:
        op.drop_index(op.f("ix_audit_events_correlation_id"), table_name="audit_events")
        op.drop_index(op.f("ix_audit_events_tenant_id"), table_name="audit_events")
        op.drop_index(op.f("ix_audit_events_actor_user_id"), table_name="audit_events")
        op.drop_table("audit_events")

    if "repository_grants" in tables:
        op.drop_index(op.f("ix_repository_grants_principal_id"), table_name="repository_grants")
        op.drop_index(op.f("ix_repository_grants_repository_id"), table_name="repository_grants")
        op.drop_index(op.f("ix_repository_grants_organization_id"), table_name="repository_grants")
        op.drop_table("repository_grants")

    if "organization_memberships" in tables:
        op.drop_index(
            op.f("ix_organization_memberships_user_id"),
            table_name="organization_memberships",
        )
        op.drop_index(
            op.f("ix_organization_memberships_organization_id"),
            table_name="organization_memberships",
        )
        op.drop_table("organization_memberships")

    if "organizations" in tables:
        op.drop_table("organizations")
