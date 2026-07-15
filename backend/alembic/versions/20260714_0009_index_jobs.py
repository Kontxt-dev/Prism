"""Add index_jobs for durable scan orchestration."""

from alembic import op
import sqlalchemy as sa

revision = "20260714_0009"
down_revision = "20260714_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "index_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("payload_json", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("target_sha", sa.String(length=64), nullable=True),
        sa.Column("lease_owner", sa.String(length=64), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_index_jobs_project_id", "index_jobs", ["project_id"])
    op.create_index("ix_index_jobs_job_type", "index_jobs", ["job_type"])
    op.create_index("ix_index_jobs_status", "index_jobs", ["status"])
    op.create_index(
        "ix_index_jobs_active",
        "index_jobs",
        ["project_id", "job_type", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_index_jobs_active", table_name="index_jobs")
    op.drop_index("ix_index_jobs_status", table_name="index_jobs")
    op.drop_index("ix_index_jobs_job_type", table_name="index_jobs")
    op.drop_index("ix_index_jobs_project_id", table_name="index_jobs")
    op.drop_table("index_jobs")
