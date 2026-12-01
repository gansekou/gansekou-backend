"""Add WhatsApp-based manual payment requests."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "c6a8e2f41d90"
down_revision = "b31d7e9a4c20"
branch_labels = None
depends_on = None


def upgrade():

    # Autoriser WHATSAPP pour les nouvelles commandes de livres.
    op.drop_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        type_="check",
    )

    op.create_check_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        "payment_method IN ('PAYPAL', 'MOBILE_MONEY', 'WHATSAPP')",
    )

    # Demandes de paiement des abonnements.
    op.create_table(
        "subscription_payment_requests",

        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),

        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),

        sa.Column(
            "plan_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),

        sa.Column(
            "amount_xaf",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "currency",
            sa.String(length=10),
            server_default="XAF",
            nullable=False,
        ),

        sa.Column(
            "payment_method",
            sa.String(length=30),
            server_default="WHATSAPP",
            nullable=False,
        ),

        sa.Column(
            "status",
            sa.String(length=20),
            server_default="PENDING",
            nullable=False,
        ),

        sa.Column(
            "external_reference",
            sa.String(length=150),
            nullable=False,
        ),

        sa.Column(
            "confirmed_by_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),

        sa.Column(
            "admin_note",
            sa.Text(),
            nullable=True,
        ),

        sa.Column(
            "confirmed_at",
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

        sa.CheckConstraint(
            "amount_xaf > 0",
            name="ck_subscription_payment_requests_amount_positive",
        ),

        sa.CheckConstraint(
            "status IN ('PENDING', 'PAID', 'REJECTED', 'CANCELLED')",
            name="ck_subscription_payment_requests_status",
        ),

        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["subscription_plans.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["confirmed_by_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.UniqueConstraint(
            "external_reference",
            name="uq_subscription_payment_requests_external_reference",
        ),
    )

    op.create_index(
        "ix_subscription_payment_requests_user_id",
        "subscription_payment_requests",
        ["user_id"],
    )

    op.create_index(
        "ix_subscription_payment_requests_plan_id",
        "subscription_payment_requests",
        ["plan_id"],
    )

    op.create_index(
        "ix_subscription_payment_requests_status",
        "subscription_payment_requests",
        ["status"],
    )


def downgrade():

    op.drop_index(
        "ix_subscription_payment_requests_status",
        table_name="subscription_payment_requests",
    )

    op.drop_index(
        "ix_subscription_payment_requests_plan_id",
        table_name="subscription_payment_requests",
    )

    op.drop_index(
        "ix_subscription_payment_requests_user_id",
        table_name="subscription_payment_requests",
    )

    op.drop_table("subscription_payment_requests")

    op.drop_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        type_="check",
    )

    op.create_check_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        "payment_method IN ('PAYPAL', 'MOBILE_MONEY')",
    )
