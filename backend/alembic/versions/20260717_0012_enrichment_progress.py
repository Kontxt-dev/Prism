"""Add enrichment progress fields to projects."""

from alembic import op
import sqlalchemy as sa

revision = "20260717_0012"
down_revision = "20260717_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("enrichment_total", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "projects",
        sa.Column("enrichment_completed", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "projects",
        sa.Column("enrichment_stage", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("projects", "enrichment_stage")
    op.drop_column("projects", "enrichment_completed")
    op.drop_column("projects", "enrichment_total")
