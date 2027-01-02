"""Focused regression tests for multichannel publication safety."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from test_marketing import author_id  # noqa: F401

from app.database.session import SessionLocal
from app.models.marketing_campaign import MarketingCampaign
from app.models.marketing_publication import MarketingConsent, MarketingPublication
from app.services import marketing_multichannel_service as multichannel


def test_latest_whatsapp_consent_must_be_granted(author_id):
    recipient = "237699123456"
    with SessionLocal() as db:
        db.query(MarketingConsent).filter_by(external_user_id=recipient).delete()
        db.add(MarketingConsent(
            channel="WHATSAPP", external_user_id=recipient,
            purpose="MARKETING", status="GRANTED", source="WEB_FORM",
            evidence={"form": "marketing-opt-in", "checked": True},
            captured_at=datetime.now(timezone.utc) - timedelta(minutes=2),
        ))
        db.add(MarketingConsent(
            channel="WHATSAPP", external_user_id=recipient,
            purpose="MARKETING", status="REVOKED", source="WHATSAPP_KEYWORD",
            evidence={"message": "STOP"},
            captured_at=datetime.now(timezone.utc),
        ))
        db.commit()
        assert not multichannel.whatsapp_marketing_consent(db, recipient)

        db.add(MarketingConsent(
            channel="WHATSAPP", external_user_id=recipient,
            purpose="MARKETING", status="GRANTED", source="WEB_FORM",
            evidence={"form": "marketing-opt-in", "checked": True},
            captured_at=datetime.now(timezone.utc) + timedelta(seconds=1),
        ))
        db.commit()
        assert multichannel.whatsapp_marketing_consent(db, recipient)


def test_network_error_becomes_uncertain_and_is_not_retried(author_id, monkeypatch):
    campaign_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        campaign = MarketingCampaign(
            id=campaign_id, title="test multichannel " + str(campaign_id),
            language="fr", destination="@gansekou", status="DRAFT",
        )
        db.add(campaign)
        db.flush()
        publication = MarketingPublication(
            campaign_id=campaign_id, channel="FACEBOOK",
            destination="page-test", content="Publication de test",
            scheduled_at=now - timedelta(seconds=1), status="SCHEDULED",
        )
        db.add(publication)
        db.commit()
        publication_id = publication.id

    async def uncertain(*args, **kwargs):
        raise httpx.ReadTimeout("provider response timed out")

    monkeypatch.setattr(multichannel.publisher, "publish", uncertain)

    async def run_once():
        with SessionLocal() as db:
            return await multichannel.process_due(db)

    assert asyncio.run(run_once()) == 1
    with SessionLocal() as db:
        publication = db.get(MarketingPublication, publication_id)
        assert publication.status == "UNCERTAIN"
        assert publication.attempt_count == 1
    assert asyncio.run(run_once()) == 0


def test_publication_channel_validation(author_id):
    from app.schemas.marketing_publication import PublicationCreate
    from pydantic import ValidationError

    base = {
        "channel": "INSTAGRAM",
        "content": "GANSEKOU",
        "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "media_url": "https://cdn.example.test/cover.jpg",
    }
    assert PublicationCreate(**base).channel == "INSTAGRAM"
    with pytest.raises(ValidationError):
        PublicationCreate(**{**base, "media_type": "VIDEO"})
