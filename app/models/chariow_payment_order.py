import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database.base import Base


class ChariowPaymentOrder(Base):

    __tablename__ = "chariow_payment_orders"

    __table_args__ = (

        CheckConstraint(
            "order_type IN ('BOOK', 'SUBSCRIPTION')",
            name="ck_chariow_orders_type",
        ),

        CheckConstraint(
            "status IN ('PENDING', 'PAID', 'FAILED', 'CANCELLED', 'REFUNDED')",
            name="ck_chariow_orders_status",
        ),

        CheckConstraint(
            "amount_xaf > 0",
            name="ck_chariow_orders_amount_positive",
        ),

        UniqueConstraint(
            "external_reference",
            name="uq_chariow_orders_external_reference",
        ),

        UniqueConstraint(
            "chariow_sale_id",
            name="uq_chariow_orders_sale_id",
        ),

        UniqueConstraint(
            "pulse_delivery_id",
            name="uq_chariow_orders_delivery_id",
        ),

        Index(
            "ix_chariow_orders_user_created",
            "user_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    content_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("contents.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("subscription_plans.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    order_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True,
    )

    chariow_product_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    external_reference: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    chariow_sale_id: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    checkout_url: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    amount_xaf: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="XAF",
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        index=True,
    )

    pulse_delivery_id: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    provider_payload: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
