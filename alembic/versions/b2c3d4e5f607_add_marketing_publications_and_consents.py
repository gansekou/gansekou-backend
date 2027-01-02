"""Add multichannel publication ledger and marketing consent evidence."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "b2c3d4e5f607"
down_revision = "9b7c6d5e4f30"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "marketing_publications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "campaign_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("marketing_campaigns.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("destination", sa.String(191), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("media_url", sa.Text(), nullable=True),
        sa.Column("media_type", sa.String(30), nullable=True),
        sa.Column("status", sa.String(20), server_default="SCHEDULED", nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_publication_id", sa.String(191), nullable=True),
        sa.Column("provider_response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "channel IN ('TELEGRAM', 'FACEBOOK', 'INSTAGRAM', 'WHATSAPP')",
            name="ck_marketing_publications_channel",
        ),
        sa.CheckConstraint(
            "status IN ('SCHEDULED', 'PUBLISHING', 'PUBLISHED', 'FAILED', 'UNCERTAIN', 'CANCELLED')",
            name="ck_marketing_publications_status",
        ),
        sa.UniqueConstraint(
            "campaign_id", "channel", "destination",
            name="uq_marketing_publications_campaign_channel_destination",
        ),
    )
    op.create_index(
        "ix_marketing_publications_due",
        "marketing_publications", ["status", "scheduled_at"],
    )

    op.create_table(
        "marketing_consents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("external_user_id", sa.String(191), nullable=False),
        sa.Column("purpose", sa.String(40), server_default="MARKETING", nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("idempotency_key", sa.String(191), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "channel IN ('WHATSAPP')", name="ck_marketing_consents_channel",
        ),
        sa.CheckConstraint(
            "status IN ('GRANTED', 'REVOKED')", name="ck_marketing_consents_status",
        ),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_marketing_consents_idempotency_key",
        ),
    )
    op.create_index(
        "ix_marketing_consents_lookup",
        "marketing_consents",
        ["channel", "external_user_id", "purpose", "captured_at"],
    )


def downgrade():
    op.drop_index("ix_marketing_consents_lookup", table_name="marketing_consents")
    op.drop_table("marketing_consents")
    op.drop_index("ix_marketing_publications_due", table_name="marketing_publications")
    op.drop_table("marketing_publications")
