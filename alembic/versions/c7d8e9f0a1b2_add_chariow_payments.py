"""Add Chariow checkout integration."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "c7d8e9f0a1b2"

down_revision = "f1a2b3c4d5e6"

branch_labels = None

depends_on = None


def upgrade():

    # Produits Chariow associés aux contenus.
    op.add_column(
        "contents",
        sa.Column(
            "chariow_product_id",
            sa.String(length=100),
            nullable=True,
        ),
    )

    # Produits Chariow associés aux formules Premium.
    op.add_column(
        "subscription_plans",
        sa.Column(
            "chariow_product_id",
            sa.String(length=100),
            nullable=True,
        ),
    )

    # Autoriser CHARIOW pour les commandes de livres.
    op.drop_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        type_="check",
    )

    op.create_check_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        "payment_method IN "
        "('PAYPAL', 'MOBILE_MONEY', 'WHATSAPP', 'CHARIOW')",
    )

    # Table des commandes Chariow.
    op.create_table(
        "chariow_payment_orders",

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
            "content_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),

        sa.Column(
            "plan_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),

        sa.Column(
            "order_type",
            sa.String(length=20),
            nullable=False,
        ),

        sa.Column(
            "chariow_product_id",
            sa.String(length=100),
            nullable=False,
        ),

        sa.Column(
            "external_reference",
            sa.String(length=150),
            nullable=False,
        ),

        sa.Column(
            "chariow_sale_id",
            sa.String(length=150),
            nullable=True,
        ),

        sa.Column(
            "checkout_url",
            sa.Text(),
            nullable=True,
        ),

        sa.Column(
            "amount_xaf",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "currency",
            sa.String(length=3),
            nullable=False,
            server_default="XAF",
        ),

        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="PENDING",
        ),

        sa.Column(
            "pulse_delivery_id",
            sa.String(length=150),
            nullable=True,
        ),

        sa.Column(
            "provider_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),

        sa.Column(
            "paid_at",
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
            "order_type IN ('BOOK', 'SUBSCRIPTION')",
            name="ck_chariow_orders_type",
        ),

        sa.CheckConstraint(
            "status IN "
            "('PENDING', 'PAID', 'FAILED', 'CANCELLED', 'REFUNDED')",
            name="ck_chariow_orders_status",
        ),

        sa.CheckConstraint(
            "amount_xaf > 0",
            name="ck_chariow_orders_amount_positive",
        ),

        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["content_id"],
            ["contents.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["subscription_plans.id"],
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.UniqueConstraint(
            "external_reference",
            name="uq_chariow_orders_external_reference",
        ),

        sa.UniqueConstraint(
            "chariow_sale_id",
            name="uq_chariow_orders_sale_id",
        ),

        sa.UniqueConstraint(
            "pulse_delivery_id",
            name="uq_chariow_orders_delivery_id",
        ),
    )

    op.create_index(
        "ix_chariow_payment_orders_user_id",
        "chariow_payment_orders",
        ["user_id"],
    )

    op.create_index(
        "ix_chariow_payment_orders_content_id",
        "chariow_payment_orders",
        ["content_id"],
    )

    op.create_index(
        "ix_chariow_payment_orders_plan_id",
        "chariow_payment_orders",
        ["plan_id"],
    )

    op.create_index(
        "ix_chariow_payment_orders_order_type",
        "chariow_payment_orders",
        ["order_type"],
    )

    op.create_index(
        "ix_chariow_payment_orders_status",
        "chariow_payment_orders",
        ["status"],
    )

    op.create_index(
        "ix_chariow_orders_user_created",
        "chariow_payment_orders",
        ["user_id", "created_at"],
    )


def downgrade():

    op.drop_index(
        "ix_chariow_orders_user_created",
        table_name="chariow_payment_orders",
    )

    op.drop_index(
        "ix_chariow_payment_orders_status",
        table_name="chariow_payment_orders",
    )

    op.drop_index(
        "ix_chariow_payment_orders_order_type",
        table_name="chariow_payment_orders",
    )

    op.drop_index(
        "ix_chariow_payment_orders_plan_id",
        table_name="chariow_payment_orders",
    )

    op.drop_index(
        "ix_chariow_payment_orders_content_id",
        table_name="chariow_payment_orders",
    )

    op.drop_index(
        "ix_chariow_payment_orders_user_id",
        table_name="chariow_payment_orders",
    )

    op.drop_table("chariow_payment_orders")

    op.drop_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        type_="check",
    )

    op.create_check_constraint(
        "ck_book_purchase_orders_payment_method",
        "book_purchase_orders",
        "payment_method IN "
        "('PAYPAL', 'MOBILE_MONEY', 'WHATSAPP')",
    )

    op.drop_column(
        "subscription_plans",
        "chariow_product_id",
    )

    op.drop_column(
        "contents",
        "chariow_product_id",
    )
