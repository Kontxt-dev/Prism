"""Add provider_account_id to oauth_connections for Jira permission mapping."""

from alembic import op
import sqlalchemy as sa

revision = "20260712_0006"
down_revision = "20260712_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "oauth_connections",
        sa.Column("provider_account_id", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("oauth_connections", "provider_account_id")
