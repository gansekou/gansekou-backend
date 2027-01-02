from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class PublicationCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    channel: Literal["TELEGRAM", "FACEBOOK", "INSTAGRAM", "WHATSAPP"]
    destination: str | None = Field(default=None, max_length=191)
    content: str = Field(min_length=1, max_length=8000)
    media_url: str | None = Field(default=None, max_length=2048)
    media_type: Literal["IMAGE"] | None = None
    scheduled_at: AwareDatetime


class PublicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    campaign_id: UUID
    channel: str
    destination: str | None
    content: str
    media_url: str | None
    media_type: str | None
    status: str
    scheduled_at: datetime
    published_at: datetime | None
    provider_publication_id: str | None
    metrics: dict | None
    last_metrics_sync_at: datetime | None
    attempt_count: int
    last_error: str | None
    created_at: datetime


class MarketingConsentCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    external_user_id: str = Field(min_length=8, max_length=191)
    status: Literal["GRANTED", "REVOKED"]
    source: Literal["WEB_FORM", "USER_ACCOUNT", "WHATSAPP_KEYWORD", "IMPORT", "ADMIN"]
    evidence: dict
    idempotency_key: str | None = Field(default=None, max_length=191)


class MarketingConsentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    channel: str
    external_user_id: str
    purpose: str
    status: str
    source: str
    evidence: dict | None
    captured_at: datetime


class PublicationFanoutCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    channels: list[Literal["TELEGRAM", "FACEBOOK", "INSTAGRAM", "WHATSAPP"]] = Field(min_length=1, max_length=4)
    scheduled_at: AwareDatetime
    media_url: str | None = Field(default=None, max_length=2048)
    media_type: Literal["IMAGE"] | None = None


class PublicationRetry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    scheduled_at: AwareDatetime | None = None
    confirmed_not_published: bool = False


class MarketingConsentSelfUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    status: Literal["GRANTED", "REVOKED"]
    consent_text_version: str = Field(min_length=1, max_length=40)
