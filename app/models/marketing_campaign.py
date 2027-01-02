import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


CAMPAIGN_STATUSES = (
    "DRAFT",
    "SCHEDULED",
    "SENDING",
    "SENT",
    "FAILED",
    "UNCERTAIN",
    "CANCELLED",
)


class MarketingChannel(Base):
    """Canal officiel et son identifiant Telegram numérique résolu."""

    __tablename__ = "marketing_channels"

    username: Mapped[str] = mapped_column(String(100), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class MarketingCampaign(Base):

    __tablename__ = "marketing_campaigns"

    __table_args__ = (
        CheckConstraint(
            "status IN ({})".format(
                ", ".join(f"'{value}'" for value in CAMPAIGN_STATUSES)
            ),
            name="ck_marketing_campaigns_status",
        ),
        # Deux publications identiques ne peuvent pas être en attente
        # en même temps (double clic, double programmation).
        Index(
            "uq_marketing_campaigns_pending_content",
            "destination",
            "content_hash",
            unique=True,
            postgresql_where=text(
                "status IN ('SCHEDULED', 'SENDING', 'UNCERTAIN')"
            ),
        ),
        Index(
            "ix_marketing_campaigns_status_scheduled_at",
            "status",
            "scheduled_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str] = mapped_column(
        String(2), nullable=False, default="fr", server_default="fr"
    )
    channel: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="TELEGRAM",
        server_default="TELEGRAM",
    )
    destination: Mapped[str] = mapped_column(String(100), nullable=False)
    destination_chat_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="DRAFT", server_default="DRAFT"
    )
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    telegram_message_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
