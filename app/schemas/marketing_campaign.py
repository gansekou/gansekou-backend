from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class _Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class CampaignCreate(_Input):
    title: str = Field(min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=4096)
    language: Literal["fr", "en"] = "fr"
    destination: str | None = Field(default=None, max_length=100)
    media_url: str | None = Field(default=None, max_length=2048)
    # Avec un contenu et une date : programmation immédiate.
    scheduled_at: AwareDatetime | None = None


class CampaignUpdate(_Input):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=4096)
    language: Literal["fr", "en"] | None = None
    media_url: str | None = Field(default=None, max_length=2048)


class CampaignGenerate(_Input):
    focus: Literal[
        "COURS", "EXERCICE", "SUJET", "LIVRE", "PREMIUM", "NOUVEAUTES"
    ] = "NOUVEAUTES"
    content_id: UUID | None = None
    instructions: str | None = Field(default=None, max_length=500)


class CampaignSchedule(_Input):
    scheduled_at: AwareDatetime


class CampaignRetry(_Input):
    scheduled_at: AwareDatetime | None = None
    # Obligatoire pour une campagne UNCERTAIN.
    confirmed_not_published: bool = False


class CampaignConfirmPublished(_Input):
    telegram_message_id: int = Field(gt=0)


class CampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    content: str | None
    media_url: str | None
    language: str
    channel: str
    destination: str
    destination_chat_id: int | None
    status: str
    scheduled_at: datetime | None
    sent_at: datetime | None
    telegram_message_id: int | None
    attempt_count: int
    last_error: str | None
    created_by_id: UUID | None
    created_at: datetime
    updated_at: datetime
