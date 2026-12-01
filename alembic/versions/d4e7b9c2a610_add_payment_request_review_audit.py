"""Add review audit fields and subscription duration snapshot."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d4e7b9c2a610"
down_revision = "c6a8e2f41d90"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "book_purchase_orders",
        sa.Column(
            "reviewed_by_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "book_purchase_orders",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_book_purchase_orders_reviewed_by_id_users",
        "book_purchase_orders",
        "users",
        ["reviewed_by_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.add_column(
        "subscription_payment_requests",
        sa.Column("duration_days", sa.Integer(), nullable=True),
    )

    # Conserver la durée des demandes déjà créées.
    op.execute(
        sa.text("""
            UPDATE subscription_payment_requests AS requests
            SET duration_days = plans.duration_days
            FROM subscription_plans AS plans
            WHERE requests.plan_id = plans.id
              AND requests.duration_days IS NULL
        """)
    )

    op.alter_column(
        "subscription_payment_requests",
        "duration_days",
        existing_type=sa.Integer(),
        nullable=False,
    )

    op.create_check_constraint(
        "ck_subscription_payment_requests_duration_positive",
        "subscription_payment_requests",
        "duration_days > 0",
    )

    op.add_column(
        "subscription_payment_requests",
        sa.Column(
            "reviewed_by_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "subscription_payment_requests",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_subscription_payment_requests_reviewed_by_id_users",
        "subscription_payment_requests",
        "users",
        ["reviewed_by_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade():
    op.drop_constraint(
        "fk_subscription_payment_requests_reviewed_by_id_users",
        "subscription_payment_requests",
        type_="foreignkey",
    )
    op.drop_column("subscription_payment_requests", "reviewed_at")
    op.drop_column("subscription_payment_requests", "reviewed_by_id")

    op.drop_constraint(
        "ck_subscription_payment_requests_duration_positive",
        "subscription_payment_requests",
        type_="check",
    )
    op.drop_column("subscription_payment_requests", "duration_days")

    op.drop_constraint(
        "fk_book_purchase_orders_reviewed_by_id_users",
        "book_purchase_orders",
        type_="foreignkey",
    )
    op.drop_column("book_purchase_orders", "reviewed_at")
    op.drop_column("book_purchase_orders", "reviewed_by_id")
