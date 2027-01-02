import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


PUBLICATION_CHANNELS = ("TELEGRAM", "FACEBOOK", "INSTAGRAM", "WHATSAPP")
PUBLICATION_STATUSES = (
    "SCHEDULED", "PUBLISHING", "PUBLISHED", "FAILED", "UNCERTAIN", "CANCELLED",
)


class MarketingPublication(Base):
    """One independently adapted and tracked delivery of a campaign."""

    __tablename__ = "marketing_publications"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('TELEGRAM', 'FACEBOOK', 'INSTAGRAM', 'WHATSAPP')",
            name="ck_marketing_publications_channel",
        ),
        CheckConstraint(
            "status IN ('SCHEDULED', 'PUBLISHING', 'PUBLISHED', 'FAILED', "
            "'UNCERTAIN', 'CANCELLED')",
            name="ck_marketing_publications_status",
        ),
        UniqueConstraint(
            "campaign_id", "channel", "destination",
            name="uq_marketing_publications_campaign_channel_destination",
        ),
        Index(
            "ix_marketing_publications_due",
            "status", "scheduled_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("marketing_campaigns.id", ondelete="CASCADE"),
        nullable=False,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    destination: Mapped[str | None] = mapped_column(String(191), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    media_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="SCHEDULED", server_default="SCHEDULED",
    )
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    provider_publication_id: Mapped[str | None] = mapped_column(
        String(191), nullable=True,
    )
    provider_response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    last_metrics_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )


class MarketingConsent(Base):
    """Append-only evidence of a marketing opt-in or opt-out."""

    __tablename__ = "marketing_consents"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('WHATSAPP')",
            name="ck_marketing_consents_channel",
        ),
        CheckConstraint(
            "status IN ('GRANTED', 'REVOKED')",
            name="ck_marketing_consents_status",
        ),
        Index(
            "ix_marketing_consents_lookup",
            "channel", "external_user_id", "purpose", "captured_at",
        ),
        UniqueConstraint(
            "idempotency_key",
            name="uq_marketing_consents_idempotency_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(191), nullable=False)
    purpose: Mapped[str] = mapped_column(
        String(40), nullable=False, default="MARKETING", server_default="MARKETING",
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(191), nullable=True)
    evidence: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
