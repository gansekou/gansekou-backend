
"""Create GANSEKOU AI Marketing tables."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "mktg_20261230"
down_revision = "d9e8f7a6b5c4"
branch_labels = None
depends_on = None


def upgrade():

    # ---------------------------------------------------------
    # MARKETING LEADS
    # ---------------------------------------------------------

    op.create_table(
        "marketing_leads",

        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),

        sa.Column(
            "telegram_user_id",
            sa.BigInteger(),
            nullable=False,
        ),

        sa.Column(
            "telegram_chat_id",
            sa.BigInteger(),
            nullable=False,
        ),

        sa.Column(
            "username",
            sa.String(length=100),
            nullable=True,
        ),

        sa.Column(
            "first_name",
            sa.String(length=150),
            nullable=True,
        ),

        sa.Column(
            "last_name",
            sa.String(length=150),
            nullable=True,
        ),

        sa.Column(
            "language_code",
            sa.String(length=10),
            nullable=True,
        ),

        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default="NEW",
        ),

        sa.Column(
            "source",
            sa.String(length=30),
            nullable=False,
            server_default="TELEGRAM",
        ),

        sa.Column(
            "last_message_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_index(
        "ix_marketing_leads_telegram_user_id",
        "marketing_leads",
        ["telegram_user_id"],
        unique=True,
    )

    # ---------------------------------------------------------
    # MARKETING TELEGRAM UPDATES
    # ---------------------------------------------------------

    op.create_table(
        "marketing_telegram_updates",

        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),

        sa.Column(
            "telegram_update_id",
            sa.BigInteger(),
            nullable=False,
        ),

        sa.Column(
            "telegram_message_id",
            sa.BigInteger(),
            nullable=True,
        ),

        sa.Column(
            "chat_id",
            sa.BigInteger(),
            nullable=False,
        ),

        sa.Column(
            "telegram_user_id",
            sa.BigInteger(),
            nullable=False,
        ),

        sa.Column(
            "lead_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("marketing_leads.id"),
            nullable=False,
        ),

        sa.Column(
            "message_text",
            sa.Text(),
            nullable=True,
        ),

        sa.Column(
            "update_type",
            sa.String(length=40),
            nullable=False,
        ),

        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),

        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_index(
        "ix_marketing_telegram_updates_update_id",
        "marketing_telegram_updates",
        ["telegram_update_id"],
        unique=True,
    )

    op.create_index(
        "ix_marketing_telegram_updates_lead_id",
        "marketing_telegram_updates",
        ["lead_id"],
    )

    # ---------------------------------------------------------
    # MARKETING ACTIONS
    # ---------------------------------------------------------

    op.create_table(
        "marketing_actions",

        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),

        sa.Column(
            "channel",
            sa.String(length=30),
            nullable=False,
            server_default="TELEGRAM",
        ),

        sa.Column(
            "action_type",
            sa.String(length=50),
            nullable=False,
        ),

        sa.Column(
            "title",
            sa.String(length=255),
            nullable=False,
        ),

        sa.Column(
            "message_text",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "target_chat_id",
            sa.BigInteger(),
            nullable=True,
        ),

        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default="PENDING_APPROVAL",
        ),

        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),

        sa.Column(
            "approved_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),

        sa.Column(
            "approved_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "sent_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "provider_message_id",
            sa.String(length=150),
            nullable=True,
        ),

        sa.Column(
            "error_message",
            sa.Text(),
            nullable=True,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_index(
        "ix_marketing_actions_status",
        "marketing_actions",
        ["status"],
    )

    op.create_index(
        "ix_marketing_actions_created_at",
        "marketing_actions",
        ["created_at"],
    )


def downgrade():

    op.drop_index(
        "ix_marketing_actions_created_at",
        table_name="marketing_actions",
    )

    op.drop_index(
        "ix_marketing_actions_status",
        table_name="marketing_actions",
    )

    op.drop_table("marketing_actions")

    op.drop_index(
        "ix_marketing_telegram_updates_lead_id",
        table_name="marketing_telegram_updates",
    )

    op.drop_index(
        "ix_marketing_telegram_updates_update_id",
        table_name="marketing_telegram_updates",
    )

    op.drop_table("marketing_telegram_updates")

    op.drop_index(
        "ix_marketing_leads_telegram_user_id",
        table_name="marketing_leads",
    )

    op.drop_table("marketing_leads")
