"""Track the last Meta insights synchronization per publication."""

from alembic import op
import sqlalchemy as sa


revision = "d4e5f6071829"
down_revision = "c3d4e5f60718"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "marketing_publications",
        sa.Column("last_metrics_sync_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("marketing_publications", "last_metrics_sync_at")
