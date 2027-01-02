""""Add non-destructive multichannel marketing conversations.

Revision ID: 9b7c6d5e4f30
Revises: a9b8c7d6e5f4
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "9b7c6d5e4f30"
down_revision = "a9b8c7d6e5f4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "marketing_channel_leads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("channel", sa.String(30), nullable=False),
        sa.Column("external_user_id", sa.String(191), nullable=False),
        sa.Column("external_conversation_id", sa.String(191), nullable=True),
        sa.Column("display_name", sa.String(200), nullable=True),
        sa.Column("username", sa.String(100), nullable=True),
        sa.Column("language_code", sa.String(10), nullable=True),
        sa.Column("status", sa.String(30), server_default="NEW", nullable=False),
        sa.Column("source", sa.String(30), server_default="META", nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "channel", "external_user_id",
            name="uq_marketing_channel_leads_channel_user",
        ),
    )
    op.create_index(
        "ix_marketing_channel_leads_channel",
        "marketing_channel_leads", ["channel"],
    )
    op.create_index(
        "ix_marketing_channel_leads_status",
        "marketing_channel_leads", ["status"],
    )

    op.create_table(
        "marketing_channel_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("channel", sa.String(30), nullable=False),
        sa.Column("provider_message_id", sa.String(191), nullable=False),
        sa.Column("lead_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("direction", sa.String(10), nullable=False),
        sa.Column("message_type", sa.String(40), server_default="text", nullable=False),
        sa.Column("message_text", sa.Text(), nullable=True),
        sa.Column("delivery_status", sa.String(30), server_default="RECEIVED", nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["lead_id"], ["marketing_channel_leads.id"], ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "channel", "provider_message_id",
            name="uq_marketing_channel_messages_provider_id",
        ),
    )
    op.create_index(
        "ix_marketing_channel_messages_channel",
        "marketing_channel_messages", ["channel"],
    )
    op.create_index(
        "ix_marketing_channel_messages_lead_id",
        "marketing_channel_messages", ["lead_id"],
    )


def downgrade():
    op.drop_table("marketing_channel_messages")
    op.drop_table("marketing_channel_leads")
