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


def test_facebook_daily_calendar_has_three_douala_slots():
    from zoneinfo import ZoneInfo

    douala = ZoneInfo("Africa/Douala")
    expected = {(6, 30), (12, 30), (19, 30)}
    actual = {
        (hour, minute)
        for hour, minute in ((6, 30), (9, 30), (12, 30), (16, 30), (19, 30))
        if multichannel.is_facebook_daily_slot(
            datetime(2027, 1, 2, hour, minute, tzinfo=douala)
        )
    }
    assert actual == expected


def test_facebook_daily_calendar_is_timezone_aware():
    douala = datetime(2027, 1, 2, 12, 30, tzinfo=__import__("zoneinfo").ZoneInfo("Africa/Douala"))
    utc_equivalent = douala.astimezone(timezone.utc)
    assert multichannel.is_facebook_daily_slot(utc_equivalent)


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


def test_user_can_manage_own_whatsapp_consent(author_id):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app.core.security import get_current_user
    from app.main import app

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=author_id, phone="+237699765432", role="ELEVE",
    )
    try:
        response = TestClient(app).post(
            "/api/v1/marketing/publications/consents/me",
            json={"status": "GRANTED", "consent_text_version": "2027-01"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201, response.text
    assert response.json()["external_user_id"] == "237699765432"
    assert response.json()["status"] == "GRANTED"


def test_whatsapp_stop_keyword_revokes_marketing_consent(author_id, monkeypatch):
    from app.services.whatsapp_marketing_service import whatsapp_marketing_service

    recipient = "237699765433"
    provider_id = "wamid." + str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(MarketingConsent(
            channel="WHATSAPP", external_user_id=recipient,
            purpose="MARKETING", status="GRANTED", source="WEB_FORM",
            evidence={"checked": True},
        ))
        db.commit()

        sent = []

        async def fake_send(to, message, channel="WHATSAPP"):
            sent.append((to, message, channel))
            return {"messages": [{"id": "wamid.confirmation"}]}

        monkeypatch.setattr(whatsapp_marketing_service, "send_text", fake_send)
        outcome = asyncio.run(whatsapp_marketing_service._process_inbound(
            db=db,
            channel="WHATSAPP",
            sender=recipient,
            provider_id=provider_id,
            text="STOP",
            message_type="text",
            contact={},
            raw_payload={"text": "STOP"},
        ))
        assert outcome == "processed"
        assert not multichannel.whatsapp_marketing_consent(db, recipient)
        assert sent and sent[0][0] == recipient


def test_campaign_generation_returns_matching_public_jpeg(author_id, monkeypatch):
    from app.models.content import Content
    from app.services.marketing_ai_service import marketing_ai_service
    from app.services.marketing_campaign_content import generate_with_media

    with SessionLocal() as db:
        content = (
            db.query(Content)
            .filter(Content.status == "APPROVED", Content.content_type == "COURS")
            .first()
        )
        assert content is not None
        content.thumbnail_url = "https://cdn.example.test/gansekou-course.jpg"
        content_id = content.id
        db.commit()

        async def fake_generate(*args, **kwargs):
            return "Un cours de mathématiques à découvrir."

        monkeypatch.setattr(marketing_ai_service, "generate_campaign", fake_generate)
        try:
            text, media_url = asyncio.run(generate_with_media(
                db, focus="COURS", content_id=content_id, prefer_media=True,
            ))
            assert "cours de mathématiques" in text.lower()
            assert media_url == "https://cdn.example.test/gansekou-course.jpg"
        finally:
            content = db.get(Content, content_id)
            content.thumbnail_url = None
            db.commit()


def test_whatsapp_webhook_updates_campaign_delivery_receipt(author_id, monkeypatch):
    from app.core.config import settings
    from app.services.whatsapp_marketing_service import whatsapp_marketing_service

    campaign_id = uuid.uuid4()
    provider_id = "wamid." + str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(MarketingCampaign(
            id=campaign_id, title="whatsapp receipt " + str(campaign_id),
            language="fr", destination="@gansekou", status="DRAFT",
        ))
        db.flush()
        publication = MarketingPublication(
            campaign_id=campaign_id, channel="WHATSAPP",
            destination="237699123457", content="Campagne test",
            scheduled_at=datetime.now(timezone.utc),
            status="PUBLISHED", provider_publication_id=provider_id,
        )
        db.add(publication)
        db.commit()
        publication_id = publication.id

        monkeypatch.setattr(settings, "MARKETING_WHATSAPP_ENABLED", True)
        payload = {
            "object": "whatsapp_business_account",
            "entry": [{
                "changes": [{
                    "value": {
                        "metadata": {},
                        "statuses": [{
                            "id": provider_id,
                            "status": "read",
                            "timestamp": str(int(datetime.now(timezone.utc).timestamp())),
                            "recipient_id": "237699123457",
                        }],
                        "messages": [],
                    },
                }],
            }],
        }
        result = asyncio.run(whatsapp_marketing_service.process_webhook_payload(db, payload))
        assert result["status_updates"] == 1
        db.refresh(db.get(MarketingPublication, publication_id))
        saved = db.get(MarketingPublication, publication_id)
        assert saved.metrics["whatsapp_delivery"]["status"] == "read"


def test_channel_copy_rejects_unverified_prices_claims_and_links(author_id, monkeypatch):
    from app.services.marketing_ai_service import marketing_ai_service
    from app.services.marketing_channel_content import adapt_campaign_copy
    from app.services.marketing_subscription_service import marketing_subscription_service

    source = (
        "Formule GANSEKOU Premium à 1500 FCFA. "
        + marketing_subscription_service.SUBSCRIPTION_URL
        + " https://t.me/GansekouAIMarketingBot"
    )

    async def valid_copy(**kwargs):
        return f"Découvrez Premium à 1 500 FCFA. {marketing_subscription_service.SUBSCRIPTION_URL}"

    monkeypatch.setattr(marketing_ai_service, "adapt_campaign", valid_copy)
    result = asyncio.run(adapt_campaign_copy(source, "FACEBOOK", "fr"))
    assert "1 500 FCFA" in result

    async def invented_copy(**kwargs):
        return "Promotion spéciale : Premium à 900 FCFA. https://app.gansekou.com/subscription"

    monkeypatch.setattr(marketing_ai_service, "adapt_campaign", invented_copy)
    with pytest.raises(ValueError):
        asyncio.run(adapt_campaign_copy(source, "FACEBOOK", "fr"))

    async def bad_link(**kwargs):
        return "Découvrez Premium. https://example.invalid/offre"

    monkeypatch.setattr(marketing_ai_service, "adapt_campaign", bad_link)
    with pytest.raises(ValueError):
        asyncio.run(adapt_campaign_copy(source, "FACEBOOK", "fr"))


def test_cancelled_parent_prevents_scheduled_publication(author_id, monkeypatch):
    campaign_id = uuid.uuid4()
    with SessionLocal() as db:
        campaign = MarketingCampaign(
            id=campaign_id, title="cancelled campaign " + str(campaign_id),
            language="fr", destination="@gansekou", status="CANCELLED",
        )
        db.add(campaign)
        db.flush()
        publication = MarketingPublication(
            campaign_id=campaign_id, channel="FACEBOOK",
            destination="page-test", content="Ne doit pas partir",
            scheduled_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            status="SCHEDULED",
        )
        db.add(publication)
        db.commit()
        publication_id = publication.id

    async def must_not_publish(*args, **kwargs):
        raise AssertionError("Une campagne annulée ne doit jamais être diffusée.")

    monkeypatch.setattr(multichannel.publisher, "publish", must_not_publish)

    async def run_once():
        with SessionLocal() as db:
            return await multichannel.process_due(db)

    assert asyncio.run(run_once()) == 1
    with SessionLocal() as db:
        assert db.get(MarketingPublication, publication_id).status == "CANCELLED"


def test_facebook_metrics_sync_persists_engagement_and_insights(author_id, monkeypatch):
    campaign_id = uuid.uuid4()
    with SessionLocal() as db:
        db.add(MarketingCampaign(
            id=campaign_id, title="facebook metrics " + str(campaign_id),
            language="fr", destination="@gansekou", status="DRAFT",
        ))
        db.flush()
        publication = MarketingPublication(
            campaign_id=campaign_id, channel="FACEBOOK",
            destination="page-test", content="Publication Facebook",
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
            published_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status="PUBLISHED", provider_publication_id="page_123_post_456",
        )
        db.add(publication)
        db.commit()
        publication_id = publication.id

    calls = []

    async def fake_meta_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if path.endswith("/insights"):
            return {"data": [
                {"name": "post_media_view", "values": [{"value": 120}]},
                {"name": "post_total_media_view_unique", "values": [{"value": 95}]},
                {"name": "post_reactions_by_type_total", "values": [{"value": {"like": 8}}]},
            ]}
        return {
            "shares": {"count": 4},
            "comments": {"summary": {"total_count": 6}},
            "reactions": {"summary": {"total_count": 8}},
        }

    monkeypatch.setattr(multichannel.publisher, "_meta_request", fake_meta_request)

    async def run_once():
        with SessionLocal() as db:
            return await multichannel.sync_due_metrics(db)

    assert asyncio.run(run_once()) == 1
    assert len(calls) == 2
    with SessionLocal() as db:
        saved = db.get(MarketingPublication, publication_id)
        assert saved.metrics["meta"]["status"] == "SUCCESS"
        assert saved.metrics["meta"]["values"]["shares"] == 4
        assert saved.metrics["meta"]["values"]["comments"] == 6
        assert saved.metrics["meta"]["values"]["post_media_view"] == 120
        assert saved.last_metrics_sync_at is not None
    assert asyncio.run(run_once()) == 0


def test_instagram_metrics_sync_does_not_invent_missing_values(author_id, monkeypatch):
    campaign_id = uuid.uuid4()
    with SessionLocal() as db:
        db.add(MarketingCampaign(
            id=campaign_id, title="instagram metrics " + str(campaign_id),
            language="fr", destination="@gansekou", status="DRAFT",
        ))
        db.flush()
        publication = MarketingPublication(
            campaign_id=campaign_id, channel="INSTAGRAM",
            destination="page-test", content="Publication Instagram",
            media_url="https://cdn.example.test/gansekou.jpg",
            media_type="IMAGE",
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
            published_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status="PUBLISHED", provider_publication_id="ig_media_789",
        )
        db.add(publication)
        db.commit()
        publication_id = publication.id

    async def fake_meta_request(method, path, **kwargs):
        assert path == "ig_media_789/insights"
        assert "views" in kwargs["params"]["metric"]
        return {"data": [
            {"name": "reach", "values": [{"value": 31}]},
            {"name": "likes", "values": []},
            {"name": "comments", "values": [{"value": 5}]},
        ]}

    monkeypatch.setattr(multichannel.publisher, "_meta_request", fake_meta_request)

    async def run_once():
        with SessionLocal() as db:
            return await multichannel.sync_due_metrics(db)

    assert asyncio.run(run_once()) == 1
    with SessionLocal() as db:
        saved = db.get(MarketingPublication, publication_id)
        values = saved.metrics["meta"]["values"]
        assert values["reach"] == 31
        assert values["comments"] == 5
        assert "likes" not in values
        assert "likes" in saved.metrics["meta"]["not_returned"]
        assert saved.metrics["meta"]["status"] == "PARTIAL"


def test_social_copy_removes_markdown():
    from app.services.marketing_text_format import clean_social_copy

    raw = "**GANSEKOU Excellence**\n\n## Prépare ton examen\n\n- Cours et exercices\n- [Découvrir](https://app.gansekou.com)"
    cleaned = clean_social_copy(raw)
    assert "**" not in cleaned
    assert "##" not in cleaned
    assert "GANSEKOU Excellence" in cleaned
    assert "Découvrir — https://app.gansekou.com" in cleaned


def test_instagram_uses_configured_professional_account_id(author_id, monkeypatch):
    from types import SimpleNamespace
    from app.core.config import settings

    monkeypatch.setattr(settings, "MARKETING_INSTAGRAM_ENABLED", True)
    monkeypatch.setattr(settings, "META_PAGE_ID", "1266034473255929")
    monkeypatch.setattr(settings, "META_PAGE_ACCESS_TOKEN", "test-page-token")
    monkeypatch.setattr(settings, "META_INSTAGRAM_ACCOUNT_ID", "17841443483975008")

    calls = []
    async def fake_meta_request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if path.endswith("/media"):
            return {"id": "ig-container-1"}
        if path.endswith("/media_publish"):
            return {"id": "ig-media-1"}
        raise AssertionError("Unexpected Instagram account lookup")

    monkeypatch.setattr(multichannel.publisher, "_meta_request", fake_meta_request)
    item = SimpleNamespace(
        channel="INSTAGRAM", content="**GANSEKOU**",
        media_url="https://cdn.example.test/gansekou.jpg",
        media_type="IMAGE",
    )

    async def run():
        with SessionLocal() as db:
            return await multichannel.publisher.publish(db, item)

    result = asyncio.run(run())
    assert result["provider_id"] == "ig-media-1"
    assert calls[0][1] == "17841443483975008/media"
    assert calls[0][2]["data"]["caption"] == "GANSEKOU"
