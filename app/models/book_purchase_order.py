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


class BookPurchaseOrder(Base):
    """Commande d'achat d'un livre."""

    __tablename__ = "book_purchase_orders"

    __table_args__ = (
        CheckConstraint(
            "amount_xaf > 0",
            name="ck_book_purchase_orders_amount_positive",
        ),
        CheckConstraint(
            "payment_method IN ('PAYPAL', 'MOBILE_MONEY', 'WHATSAPP', 'CHARIOW')",
            name="ck_book_purchase_orders_payment_method",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'PAID', 'FAILED', 'CANCELLED', 'REFUNDED')",
            name="ck_book_purchase_orders_status",
        ),
        UniqueConstraint(
            "external_reference",
            name="uq_book_purchase_orders_external_reference",
        ),
        UniqueConstraint(
            "provider_reference",
            name="uq_book_purchase_orders_provider_reference",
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

    content_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("contents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount_xaf: Mapped[int] = mapped_column(Integer, nullable=False)

    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="XAF",
        server_default="XAF",
    )

    payment_method: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    provider: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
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

    provider_reference: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    paypal_order_id: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
        index=True,
    )

    paypal_capture_id: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
        index=True,
    )

    paypal_amount: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    paypal_currency: Mapped[str | None] = mapped_column(
        String(3),
        nullable=True,
    )

    paypal_approval_url: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    mobile_money_phone: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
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

    admin_note: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    paid_at: Mapped[DateTime | None] = mapped_column(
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

    user = relationship("User", foreign_keys=[user_id])
    content = relationship("Content")
    confirmed_by = relationship("User", foreign_keys=[confirmed_by_id])
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_id])


class BookEntitlement(Base):
    """Droit d'accès permanent à un livre acheté."""

    __tablename__ = "book_entitlements"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "content_id",
            name="uq_book_entitlements_user_content",
        ),
        UniqueConstraint(
            "order_id",
            name="uq_book_entitlements_order",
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

    content_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("contents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("book_purchase_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )

    granted_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    revoked_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user = relationship("User")
    content = relationship("Content")
    order = relationship("BookPurchaseOrder")

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

