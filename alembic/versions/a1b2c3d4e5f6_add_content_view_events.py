
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a1b2c3d4e5f6"
down_revision = "e5a1c8d3f6b2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "content_view_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "content_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("contents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_index(
        "ix_content_view_events_user_id",
        "content_view_events",
        ["user_id"],
    )

    op.create_index(
        "ix_content_view_events_content_id",
        "content_view_events",
        ["content_id"],
    )


def downgrade():
    op.drop_index(
        "ix_content_view_events_content_id",
        table_name="content_view_events",
    )

    op.drop_index(
        "ix_content_view_events_user_id",
        table_name="content_view_events",
    )

    op.drop_table("content_view_events")
