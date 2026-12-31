from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


class MarketingActionCreate(BaseModel):

    channel: str = Field(
        default="TELEGRAM",
        pattern="^TELEGRAM$",
    )

    action_type: str = Field(
        default="MESSAGE",
        max_length=40,
    )

    title: str | None = Field(
        default=None,
        max_length=200,
    )

    message_text: str = Field(
        min_length=1,
        max_length=4096,
    )

    target_chat_id: int | None = None


class MarketingActionOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    channel: str
    action_type: str
    title: str | None
    message_text: str
    target_chat_id: int | None
    status: str

    created_by_id: UUID | None
    approved_by_id: UUID | None

    approved_at: datetime | None
    sent_at: datetime | None

    provider_message_id: int | None
    error_message: str | None

    created_at: datetime


class MarketingLeadOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID

    telegram_user_id: int
    telegram_chat_id: int

    username: str | None
    first_name: str | None
    last_name: str | None
    language_code: str | None

    status: str
    source: str

    last_message_at: datetime | None
    created_at: datetime



class MarketingLeadStatusUpdate(BaseModel):
    status: Literal[
        "NEEDS_HUMAN",
        "IN_PROGRESS",
        "RESOLVED",
    ]


class MarketingTelegramUpdateOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    telegram_update_id: int
    telegram_message_id: int | None
    chat_id: int
    telegram_user_id: int | None
    message_text: str | None
    update_type: str
    received_at: datetime

