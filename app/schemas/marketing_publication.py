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
    media_type: Literal["IMAGE", "VIDEO"] | None = None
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
    attempt_count: int
    last_error: str | None
    created_at: datetime
