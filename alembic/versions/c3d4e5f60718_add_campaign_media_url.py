"""Add optional public campaign media URL for Instagram fanout."""

from alembic import op
import sqlalchemy as sa


revision = "c3d4e5f60718"
down_revision = "b2c3d4e5f607"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "marketing_campaigns",
        sa.Column("media_url", sa.Text(), nullable=True),
    )


def downgrade():
    op.drop_column("marketing_campaigns", "media_url")
