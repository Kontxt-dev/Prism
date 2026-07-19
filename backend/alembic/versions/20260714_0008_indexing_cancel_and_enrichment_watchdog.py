"""Add indexing cancel + enrichment heartbeat fields."""

from alembic import op
import sqlalchemy as sa

revision = "20260714_0008"
down_revision = "20260713_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("enrichment_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "projects",
        sa.Column("enrichment_offset", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "projects",
        sa.Column("index_cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "projects",
        sa.Column("index_cancel_reason", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("projects", "index_cancel_reason")
    op.drop_column("projects", "index_cancelled_at")
    op.drop_column("projects", "enrichment_offset")
    op.drop_column("projects", "enrichment_heartbeat_at")
