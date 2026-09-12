"""Team tenancy foundation: org FKs, overlay projects, password flags.

Revision ID: 20260910_0022
Revises: 20260826_0021
Create Date: 2026-09-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260910_0022"
down_revision = "20260826_0021"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _indexes(bind, table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    user_cols = _columns(bind, "users")
    org_cols = _columns(bind, "organizations") if "organizations" in tables else set()
    project_cols = _columns(bind, "projects")
    oauth_cols = _columns(bind, "oauth_connections")

    if "first_name" not in user_cols:
        op.add_column("users", sa.Column("first_name", sa.Text(), nullable=True))
    if "last_name" not in user_cols:
        op.add_column("users", sa.Column("last_name", sa.Text(), nullable=True))
    if "must_change_password" not in user_cols:
        op.add_column(
            "users",
            sa.Column(
                "must_change_password",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
    if "provisioned_by_user_id" not in user_cols:
        op.add_column(
            "users",
            sa.Column("provisioned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            op.f("fk_users_provisioned_by_user_id_users"),
            "users",
            "users",
            ["provisioned_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )

    if "created_by_user_id" not in org_cols:
        op.add_column(
            "organizations",
            sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            op.f("fk_organizations_created_by_user_id_users"),
            "organizations",
            "users",
            ["created_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )
    if "slug" not in org_cols:
        op.add_column("organizations", sa.Column("slug", sa.String(length=80), nullable=True))

    org_indexes = _indexes(bind, "organizations") if "organizations" in tables else set()
    if "uq_organizations_slug" not in org_indexes:
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_organizations_slug "
            "ON organizations (slug) WHERE slug IS NOT NULL"
        )

    membership_indexes = (
        _indexes(bind, "organization_memberships")
        if "organization_memberships" in tables
        else set()
    )
    if "uq_org_memberships_org_user" not in membership_indexes:
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_org_memberships_org_user "
            "ON organization_memberships (organization_id, user_id)"
        )

    if "organization_id" not in project_cols:
        op.add_column(
            "projects",
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            op.f("fk_projects_organization_id_organizations"),
            "projects",
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(
            op.f("ix_projects_organization_id"),
            "projects",
            ["organization_id"],
            unique=False,
        )
    if "is_overlay" not in project_cols:
        op.add_column(
            "projects",
            sa.Column(
                "is_overlay",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )

    if "organization_id" not in oauth_cols:
        op.add_column(
            "oauth_connections",
            sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            op.f("fk_oauth_connections_organization_id_organizations"),
            "oauth_connections",
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="SET NULL",
        )
    if "connected_by_user_id" not in oauth_cols:
        op.add_column(
            "oauth_connections",
            sa.Column("connected_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            op.f("fk_oauth_connections_connected_by_user_id_users"),
            "oauth_connections",
            "users",
            ["connected_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )
    oauth_indexes = _indexes(bind, "oauth_connections")
    if "uq_oauth_connections_org_provider" not in oauth_indexes:
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_oauth_connections_org_provider "
            "ON oauth_connections (organization_id, provider) "
            "WHERE organization_id IS NOT NULL"
        )

    if "project_device_links" not in tables:
        op.create_table(
            "project_device_links",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["project_id"],
                ["projects.id"],
                name=op.f("fk_project_device_links_project_id_projects"),
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["device_id"],
                ["agent_devices.id"],
                name=op.f("fk_project_device_links_device_id_agent_devices"),
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                name=op.f("fk_project_device_links_user_id_users"),
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_project_device_links")),
            sa.UniqueConstraint(
                "project_id",
                "user_id",
                name="uq_project_device_links_project_user",
            ),
        )

    if "project_overlays" not in tables:
        op.create_table(
            "project_overlays",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("parent_project_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("overlay_project_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("git_branch", sa.Text(), nullable=True),
            sa.Column("ahead_count", sa.Integer(), server_default=sa.text("0"), nullable=True),
            sa.Column("status", sa.Text(), server_default=sa.text("'idle'"), nullable=True),
            sa.Column("last_merkle", sa.Text(), nullable=True),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("enrichment_total", sa.Integer(), nullable=True),
            sa.Column("enrichment_completed", sa.Integer(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["parent_project_id"],
                ["projects.id"],
                name=op.f("fk_project_overlays_parent_project_id_projects"),
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                name=op.f("fk_project_overlays_user_id_users"),
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["overlay_project_id"],
                ["projects.id"],
                name=op.f("fk_project_overlays_overlay_project_id_projects"),
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_project_overlays")),
            sa.UniqueConstraint(
                "parent_project_id",
                "user_id",
                name="uq_project_overlays_parent_user",
            ),
        )

    op.execute(
        """
        INSERT INTO organizations (id, name, created_by_user_id, created_at)
        SELECT gen_random_uuid(), u.email || '''s Team', u.id, now()
        FROM users u
        WHERE NOT EXISTS (
            SELECT 1 FROM organizations o WHERE o.created_by_user_id = u.id
        )
        """
    )
    op.execute(
        """
        INSERT INTO organization_memberships (id, organization_id, user_id, role)
        SELECT gen_random_uuid(), o.id, u.id, 'owner'
        FROM users u
        JOIN organizations o ON o.created_by_user_id = u.id
        WHERE NOT EXISTS (
            SELECT 1 FROM organization_memberships m
            WHERE m.organization_id = o.id AND m.user_id = u.id
        )
        """
    )
    op.execute(
        """
        UPDATE projects p
        SET organization_id = (
            SELECT o.id FROM organizations o
            WHERE o.created_by_user_id = p.user_id
            LIMIT 1
        )
        WHERE p.organization_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE oauth_connections c
        SET organization_id = (
            SELECT o.id FROM organizations o
            WHERE o.created_by_user_id = c.user_id
            LIMIT 1
        )
        WHERE c.organization_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE users
        SET first_name = NULLIF(split_part(coalesce(full_name, ''), ' ', 1), ''),
            last_name = NULLIF(split_part(coalesce(full_name, ''), ' ', 2), '')
        WHERE first_name IS NULL
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "project_overlays" in tables:
        op.drop_table("project_overlays")
    if "project_device_links" in tables:
        op.drop_table("project_device_links")
    oauth_indexes = _indexes(bind, "oauth_connections") if "oauth_connections" in tables else set()
    if "uq_oauth_connections_org_provider" in oauth_indexes:
        op.execute("DROP INDEX IF EXISTS uq_oauth_connections_org_provider")
    oauth_cols = _columns(bind, "oauth_connections") if "oauth_connections" in tables else set()
    if "connected_by_user_id" in oauth_cols:
        op.drop_constraint(
            op.f("fk_oauth_connections_connected_by_user_id_users"),
            "oauth_connections",
            type_="foreignkey",
        )
        op.drop_column("oauth_connections", "connected_by_user_id")
    if "organization_id" in oauth_cols:
        op.drop_constraint(
            op.f("fk_oauth_connections_organization_id_organizations"),
            "oauth_connections",
            type_="foreignkey",
        )
        op.drop_column("oauth_connections", "organization_id")
    project_cols = _columns(bind, "projects")
    if "is_overlay" in project_cols:
        op.drop_column("projects", "is_overlay")
    if "organization_id" in project_cols:
        op.drop_index(op.f("ix_projects_organization_id"), table_name="projects")
        op.drop_constraint(
            op.f("fk_projects_organization_id_organizations"),
            "projects",
            type_="foreignkey",
        )
        op.drop_column("projects", "organization_id")
    membership_indexes = (
        _indexes(bind, "organization_memberships")
        if "organization_memberships" in tables
        else set()
    )
    if "uq_org_memberships_org_user" in membership_indexes:
        op.execute("DROP INDEX IF EXISTS uq_org_memberships_org_user")
    org_indexes = _indexes(bind, "organizations") if "organizations" in tables else set()
    if "uq_organizations_slug" in org_indexes:
        op.execute("DROP INDEX IF EXISTS uq_organizations_slug")
    org_cols = _columns(bind, "organizations") if "organizations" in tables else set()
    if "slug" in org_cols:
        op.drop_column("organizations", "slug")
    if "created_by_user_id" in org_cols:
        op.drop_constraint(
            op.f("fk_organizations_created_by_user_id_users"),
            "organizations",
            type_="foreignkey",
        )
        op.drop_column("organizations", "created_by_user_id")
    user_cols = _columns(bind, "users")
    if "provisioned_by_user_id" in user_cols:
        op.drop_constraint(
            op.f("fk_users_provisioned_by_user_id_users"),
            "users",
            type_="foreignkey",
        )
        op.drop_column("users", "provisioned_by_user_id")
    if "must_change_password" in user_cols:
        op.drop_column("users", "must_change_password")
    if "last_name" in user_cols:
        op.drop_column("users", "last_name")
    if "first_name" in user_cols:
        op.drop_column("users", "first_name")
