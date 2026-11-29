"""Add book purchase orders and permanent entitlements.

Revision ID: b31d7e9a4c20
Revises: 9a4f2c7d1e60
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "b31d7e9a4c20"
down_revision = "9a4f2c7d1e60"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "book_purchase_orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount_xaf", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(10), server_default="XAF", nullable=False),
        sa.Column("payment_method", sa.String(30), nullable=False),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), server_default="PENDING", nullable=False),
        sa.Column("external_reference", sa.String(150), nullable=False),
        sa.Column("provider_reference", sa.String(150), nullable=True),
        sa.Column("paypal_order_id", sa.String(150), nullable=True),
        sa.Column("paypal_capture_id", sa.String(150), nullable=True),
        sa.Column("mobile_money_phone", sa.String(30), nullable=True),
        sa.Column("confirmed_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("admin_note", sa.Text(), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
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
            name="ck_book_purchase_orders_amount_positive",
        ),
        sa.CheckConstraint(
            "payment_method IN ('PAYPAL', 'MOBILE_MONEY')",
            name="ck_book_purchase_orders_payment_method",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PAID', 'FAILED', 'CANCELLED', 'REFUNDED')",
            name="ck_book_purchase_orders_status",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["contents.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "external_reference",
            name="uq_book_purchase_orders_external_reference",
        ),
        sa.UniqueConstraint(
            "provider_reference",
            name="uq_book_purchase_orders_provider_reference",
        ),
    )

    op.create_index(
        "ix_book_purchase_orders_user_id",
        "book_purchase_orders",
        ["user_id"],
    )
    op.create_index(
        "ix_book_purchase_orders_content_id",
        "book_purchase_orders",
        ["content_id"],
    )
    op.create_index(
        "ix_book_purchase_orders_status",
        "book_purchase_orders",
        ["status"],
    )
    op.create_index(
        "ix_book_purchase_orders_paypal_order_id",
        "book_purchase_orders",
        ["paypal_order_id"],
    )
    op.create_index(
        "ix_book_purchase_orders_paypal_capture_id",
        "book_purchase_orders",
        ["paypal_capture_id"],
    )

    op.create_table(
        "book_entitlements",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["content_id"], ["contents.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["book_purchase_orders.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "content_id",
            name="uq_book_entitlements_user_content",
        ),
        sa.UniqueConstraint(
            "order_id",
            name="uq_book_entitlements_order",
        ),
    )

    op.create_index(
        "ix_book_entitlements_user_id",
        "book_entitlements",
        ["user_id"],
    )
    op.create_index(
        "ix_book_entitlements_content_id",
        "book_entitlements",
        ["content_id"],
    )


def downgrade():
    op.drop_index(
        "ix_book_entitlements_content_id",
        table_name="book_entitlements",
    )
    op.drop_index(
        "ix_book_entitlements_user_id",
        table_name="book_entitlements",
    )
    op.drop_table("book_entitlements")

    op.drop_index(
        "ix_book_purchase_orders_paypal_capture_id",
        table_name="book_purchase_orders",
    )
    op.drop_index(
        "ix_book_purchase_orders_paypal_order_id",
        table_name="book_purchase_orders",
    )
    op.drop_index(
        "ix_book_purchase_orders_status",
        table_name="book_purchase_orders",
    )
    op.drop_index(
        "ix_book_purchase_orders_content_id",
        table_name="book_purchase_orders",
    )
    op.drop_index(
        "ix_book_purchase_orders_user_id",
        table_name="book_purchase_orders",
    )
    op.drop_table("book_purchase_orders")
