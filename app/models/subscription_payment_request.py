import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database.base import Base


class SubscriptionPaymentRequest(Base):
    """Demande de paiement d'abonnement via WhatsApp."""

    __tablename__ = "subscription_payment_requests"

    __table_args__ = (
        CheckConstraint(
            "amount_xaf > 0",
            name="ck_subscription_payment_requests_amount_positive",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'PAID', 'REJECTED', 'CANCELLED')",
            name="ck_subscription_payment_requests_status",
        ),
        CheckConstraint(
            "duration_days > 0",
            name="ck_subscription_payment_requests_duration_positive",
        ),
        UniqueConstraint(
            "external_reference",
            name="uq_subscription_payment_requests_external_reference",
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

    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("subscription_plans.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount_xaf: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="XAF",
        server_default="XAF",
    )

    payment_method: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="WHATSAPP",
        server_default="WHATSAPP",
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        server_default="PENDING",
        index=True,
    )

    external_reference: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    admin_note: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    confirmed_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    duration_days: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    
    reviewed_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user = relationship("User", foreign_keys=[user_id])
    plan = relationship("SubscriptionPlan")
    confirmed_by = relationship("User", foreign_keys=[confirmed_by_id])
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_id])
