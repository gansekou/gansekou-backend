"""Add initial GANSEKOU AI Marketing Telegram foundation."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "e1f2a3b4c5d6"

down_revision = "d9e8f7a6b5c4"

branch_labels = None

depends_on = None


def upgrade():

    # ========================================================
    # PROSPECTS
    # ========================================================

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
            server_default="NEW",
            nullable=False,
        ),

        sa.Column(
            "source",
            sa.String(length=30),
            server_default="TELEGRAM",
            nullable=False,
        ),

        sa.Column(
            "last_message_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),

        sa.UniqueConstraint(
            "telegram_user_id",
            name="uq_marketing_leads_telegram_user_id",
        ),
    )

    op.create_index(
        "ix_marketing_leads_telegram_chat_id",
        "marketing_leads",
        ["telegram_chat_id"],
    )

    op.create_index(
        "ix_marketing_leads_status",
        "marketing_leads",
        ["status"],
    )

    # ========================================================
    # TELEGRAM UPDATES
    # ========================================================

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
            nullable=True,
        ),

        sa.Column(
            "lead_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),

        sa.Column(
            "message_text",
            sa.Text(),
            nullable=True,
        ),

        sa.Column(
            "update_type",
            sa.String(length=40),
            server_default="MESSAGE",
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
            server_default=sa.func.now(),
            nullable=False,
        ),

        sa.ForeignKeyConstraint(
            ["lead_id"],
            ["marketing_leads.id"],
            ondelete="SET NULL",
        ),

        sa.UniqueConstraint(
            "telegram_update_id",
            name="uq_marketing_telegram_updates_update_id",
        ),
    )

    op.create_index(
        "ix_marketing_telegram_updates_chat_id",
        "marketing_telegram_updates",
        ["chat_id"],
    )

    op.create_index(
        "ix_marketing_telegram_updates_telegram_user_id",
        "marketing_telegram_updates",
        ["telegram_user_id"],
    )

    # ========================================================
    # ACTIONS MARKETING
    # ========================================================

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
            server_default="TELEGRAM",
            nullable=False,
        ),

        sa.Column(
            "action_type",
            sa.String(length=40),
            server_default="MESSAGE",
            nullable=False,
        ),

        sa.Column(
            "title",
            sa.String(length=200),
            nullable=True,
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
            server_default="PENDING_APPROVAL",
            nullable=False,
        ),

        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),

        sa.Column(
            "approved_by_id",
            postgresql.UUID(as_uuid=True),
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
            sa.BigInteger(),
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
            server_default=sa.func.now(),
            nullable=False,
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),

        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),

        sa.ForeignKeyConstraint(
            ["approved_by_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
    )

    op.create_index(
        "ix_marketing_actions_channel",
        "marketing_actions",
        ["channel"],
    )

    op.create_index(
        "ix_marketing_actions_status",
        "marketing_actions",
        ["status"],
    )


def downgrade():

    op.drop_index(
        "ix_marketing_actions_status",
        table_name="marketing_actions",
    )

    op.drop_index(
        "ix_marketing_actions_channel",
        table_name="marketing_actions",
    )

    op.drop_table("marketing_actions")

    op.drop_index(
        "ix_marketing_telegram_updates_telegram_user_id",
        table_name="marketing_telegram_updates",
    )

    op.drop_index(
        "ix_marketing_telegram_updates_chat_id",
        table_name="marketing_telegram_updates",
    )

    op.drop_table("marketing_telegram_updates")

    op.drop_index(
        "ix_marketing_leads_status",
        table_name="marketing_leads",
    )

    op.drop_index(
        "ix_marketing_leads_telegram_chat_id",
        table_name="marketing_leads",
    )

    op.drop_table("marketing_leads")
