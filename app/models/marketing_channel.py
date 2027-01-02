import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime, ForeignKey, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


class MarketingChannelLead(Base):
    """Prospect identity scoped to a messaging channel."""

    __tablename__ = "marketing_channel_leads"
    __table_args__ = (
        UniqueConstraint(
            "channel", "external_user_id",
            name="uq_marketing_channel_leads_channel_user",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )
    channel: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    external_user_id: Mapped[str] = mapped_column(String(191), nullable=False)
    external_conversation_id: Mapped[str | None] = mapped_column(
        String(191), nullable=True,
    )
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    language_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="NEW", server_default="NEW",
        index=True,
    )
    source: Mapped[str] = mapped_column(
        String(30), nullable=False, default="META", server_default="META",
    )
    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )

    messages = relationship(
        "MarketingChannelMessage", back_populates="lead",
        cascade="all, delete-orphan",
    )


class MarketingChannelMessage(Base):
    """Inbound and outbound message ledger for WhatsApp and future Meta channels."""

    __tablename__ = "marketing_channel_messages"
    __table_args__ = (
        UniqueConstraint(
            "channel", "provider_message_id",
            name="uq_marketing_channel_messages_provider_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )
    channel: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    provider_message_id: Mapped[str] = mapped_column(
        String(191), nullable=False,
    )
    lead_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("marketing_channel_leads.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    message_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="text", server_default="text",
    )
    message_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivery_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="RECEIVED", server_default="RECEIVED",
    )
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    lead = relationship("MarketingChannelLead", back_populates="messages")
