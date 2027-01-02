"""Add GANSEKOU AI Marketing automatic campaigns."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "f7a8b9c0d1e2"

down_revision = "e1f2a3b4c5d6"

branch_labels = None

depends_on = None


def upgrade():

    op.create_table(
        "marketing_channels",
        sa.Column("username", sa.String(length=100), primary_key=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "marketing_campaigns",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "language", sa.String(length=2),
            server_default="fr", nullable=False,
        ),
        sa.Column(
            "channel", sa.String(length=30),
            server_default="TELEGRAM", nullable=False,
        ),
        sa.Column("destination", sa.String(length=100), nullable=False),
        sa.Column("destination_chat_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "status", sa.String(length=20),
            server_default="DRAFT", nullable=False,
        ),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("telegram_message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "attempt_count", sa.Integer(), server_default="0", nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'SCHEDULED', 'SENDING', 'SENT', 'FAILED', "
            "'UNCERTAIN', 'CANCELLED')",
            name="ck_marketing_campaigns_status",
        ),
    )

    op.create_index(
        "uq_marketing_campaigns_pending_content",
        "marketing_campaigns",
        ["destination", "content_hash"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('SCHEDULED', 'SENDING', 'UNCERTAIN')"
        ),
    )

    op.create_index(
        "ix_marketing_campaigns_status_scheduled_at",
        "marketing_campaigns",
        ["status", "scheduled_at"],
    )


def downgrade():

    op.drop_table("marketing_campaigns")
    op.drop_table("marketing_channels")
