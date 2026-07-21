"""Add semantic_lag to projects."""

from alembic import op
import sqlalchemy as sa

revision = "20260717_0015"
down_revision = "20260717_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("projects")}
    if "semantic_lag" not in columns:
        op.add_column(
            "projects",
            sa.Column(
                "semantic_lag",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("projects")}
    if "semantic_lag" in columns:
        op.drop_column("projects", "semantic_lag")
