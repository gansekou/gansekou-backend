
"""Prevent duplicate daily Telegram automation slots."""

from alembic import op
import sqlalchemy as sa

revision = "a9b8c7d6e5f4"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "uq_marketing_campaigns_daily_slot",
        "marketing_campaigns",
        ["title"],
        unique=True,
        postgresql_where=sa.text(
            "title LIKE 'AUTO_TG:%'"
        ),
    )


def downgrade():
    op.drop_index(
        "uq_marketing_campaigns_daily_slot",
        table_name="marketing_campaigns",
    )
