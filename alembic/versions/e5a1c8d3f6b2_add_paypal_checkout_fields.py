"""Add PayPal Checkout fields for book purchases and subscriptions."""

from alembic import op
import sqlalchemy as sa


revision = "e5a1c8d3f6b2"
down_revision = "d4e7b9c2a610"
branch_labels = None
depends_on = None


def upgrade():

    # Commandes de livres
    op.add_column(
        "book_purchase_orders",
        sa.Column("paypal_amount", sa.String(30), nullable=True),
    )

    op.add_column(
        "book_purchase_orders",
        sa.Column("paypal_currency", sa.String(3), nullable=True),
    )

    op.add_column(
        "book_purchase_orders",
        sa.Column("paypal_approval_url", sa.Text(), nullable=True),
    )

    # Transactions d'abonnement
    op.alter_column(
        "payment_transactions",
        "phone_number",
        existing_type=sa.String(30),
        nullable=True,
    )

    op.add_column(
        "payment_transactions",
        sa.Column("paypal_order_id", sa.String(150), nullable=True),
    )

    op.add_column(
        "payment_transactions",
        sa.Column("paypal_capture_id", sa.String(150), nullable=True),
    )

    op.add_column(
        "payment_transactions",
        sa.Column("paypal_amount", sa.String(30), nullable=True),
    )

    op.add_column(
        "payment_transactions",
        sa.Column("paypal_currency", sa.String(3), nullable=True),
    )

    op.add_column(
        "payment_transactions",
        sa.Column("paypal_approval_url", sa.String(1000), nullable=True),
    )

    op.add_column(
        "payment_transactions",
        sa.Column("duration_days", sa.Integer(), nullable=True),
    )

    op.create_index(
        "ix_payment_transactions_paypal_order_id",
        "payment_transactions",
        ["paypal_order_id"],
    )

    op.create_index(
        "ix_payment_transactions_paypal_capture_id",
        "payment_transactions",
        ["paypal_capture_id"],
    )


def downgrade():

    op.drop_index(
        "ix_payment_transactions_paypal_capture_id",
        table_name="payment_transactions",
    )

    op.drop_index(
        "ix_payment_transactions_paypal_order_id",
        table_name="payment_transactions",
    )

    op.drop_column("payment_transactions", "duration_days")
    op.drop_column("payment_transactions", "paypal_approval_url")
    op.drop_column("payment_transactions", "paypal_currency")
    op.drop_column("payment_transactions", "paypal_amount")
    op.drop_column("payment_transactions", "paypal_capture_id")
    op.drop_column("payment_transactions", "paypal_order_id")

    op.alter_column(
        "payment_transactions",
        "phone_number",
        existing_type=sa.String(30),
        nullable=False,
    )

    op.drop_column("book_purchase_orders", "paypal_approval_url")
    op.drop_column("book_purchase_orders", "paypal_currency")
    op.drop_column("book_purchase_orders", "paypal_amount")
