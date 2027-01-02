"""
Moteur de campagnes : vrai PostgreSQL, Telegram et IA simulés.
Rien n'est publié sur le canal réel. Même lancement que test_marketing.py.
"""

# Doit précéder les imports « app » : il pose l'environnement de test.
from test_marketing import LLM, Telegram, author_id  # noqa: F401

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.security import get_current_user
from app.database.session import SessionLocal
from app.main import app
from app.models import MarketingCampaign, MarketingChannel, SubscriptionPlan
from app.services import marketing_campaign_content as generator
from app.services import marketing_campaign_service as engine
from app.services import telegram_marketing_service as tg
from app.services.marketing_ai_service import marketing_ai_service

BASE = "/api/v1/marketing/campaigns"
CHANNEL_ID = -1001234567890


class Channel(Telegram):
    """Ajoute getMe, getChat et getChatMember à la doublure existante."""

    def __init__(self):
        super().__init__()
        self.member = {"status": "administrator", "can_post_messages": True}

    def handle(self, request):
        method = request.url.path.rsplit("/", 1)[-1]
        replies = {
            "getMe": {"id": 7, "username": "GansekouAIMarketingBot"},
            "getChat": {"id": CHANNEL_ID, "type": "channel", "title": "GANSEKOU"},
            "getChatMember": self.member,
        }
        if method in replies:
            return httpx.Response(200, json={"ok": True, "result": replies[method]})
        return super().handle(request)


@pytest.fixture
def channel(monkeypatch, author_id):
    fake = Channel()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        tg.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(fake.handle), **kw),
    )
    monkeypatch.setattr(tg, "BACKOFF_SECONDS", (0, 0))
    monkeypatch.setattr(engine, "PAUSE_BETWEEN_SENDS_SECONDS", 0)
    with SessionLocal() as db:
        db.query(MarketingCampaign).delete()
        db.query(MarketingChannel).delete()
        db.commit()
    return fake


@pytest.fixture
def admin(author_id):
    app.dependency_overrides[get_current_user] = (
        lambda: SimpleNamespace(id=author_id, role="ADMIN")
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def iso(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def create(admin, content=None, **extra):
    response = admin.post(BASE, json={
        "title": "t", "content": content or f"Annonce {uuid.uuid4()}", **extra,
    })
    assert response.status_code == 201, response.text
    return response.json()


def run():
    async def go():
        with SessionLocal() as db:
            return await engine.run_due(db)
    return asyncio.run(go())


def update_row(campaign_id, **values):
    with SessionLocal() as db:
        db.query(MarketingCampaign).filter_by(id=uuid.UUID(campaign_id)).update(values)
        db.commit()


def get(admin, campaign):
    return admin.get(f"{BASE}/{campaign['id']}").json()


def test_creation_puis_programmation(channel, admin):
    campaign = create(admin)
    assert campaign["status"] == "DRAFT" and campaign["destination"] == "@gansekou"
    when = iso(hours=1)
    body = admin.post(f"{BASE}/{campaign['id']}/schedule", json={"scheduled_at": when}).json()
    assert body["status"] == "SCHEDULED" and body["scheduled_at"]
    assert run() == 0 and channel.sent == []          # pas encore échue
    assert [c["id"] for c in admin.get(f"{BASE}?status=scheduled").json()] == [campaign["id"]]


def test_dates_refusees(channel, admin):
    campaign = create(admin)
    url = f"{BASE}/{campaign['id']}/schedule"
    assert admin.post(url, json={"scheduled_at": "2030-01-01T10:00:00"}).status_code == 422
    assert admin.post(url, json={"scheduled_at": iso(hours=-1)}).status_code == 422
    empty = admin.post(BASE, json={"title": "vide"}).json()
    assert admin.post(f"{BASE}/{empty['id']}/schedule",
                      json={"scheduled_at": iso(hours=1)}).status_code == 409


def test_publication_a_l_echeance_une_seule_fois(channel, admin):
    content = "Nouveau sur GANSEKOU : https://app.gansekou.com/a_b_c *ici*"
    campaign = create(admin, content, scheduled_at=iso(seconds=0))
    assert run() == 1 and run() == 0
    body = get(admin, campaign)
    assert channel.sent == [(CHANNEL_ID, content)]    # texte non modifié
    assert body["status"] == "SENT" and body["telegram_message_id"] == 1
    assert body["sent_at"] and body["attempt_count"] == 1
    assert body["destination_chat_id"] == CHANNEL_ID
    with SessionLocal() as db:
        assert db.get(MarketingChannel, "@gansekou").chat_id == CHANNEL_ID
    for path in ["cancel", "retry"]:
        assert admin.post(f"{BASE}/{campaign['id']}/{path}", json={}).status_code == 409


def test_echec_puis_relance(channel, admin):
    campaign = create(admin, scheduled_at=iso(seconds=0))
    channel.failures[CHANNEL_ID] = [400]
    run()
    body = get(admin, campaign)
    assert body["status"] == "FAILED" and "400" in body["last_error"]
    assert "SECRET-TOKEN" not in body["last_error"]
    assert run() == 0                                  # pas de relance seule
    assert admin.post(f"{BASE}/{campaign['id']}/retry", json={}).status_code == 200
    run()
    assert get(admin, campaign)["status"] == "SENT" and len(channel.sent) == 1


def test_tentatives_limitees(channel, admin):
    campaign = create(admin, scheduled_at=iso(seconds=0))
    update_row(campaign["id"], status="FAILED", attempt_count=engine.MAX_ATTEMPTS)
    assert admin.post(f"{BASE}/{campaign['id']}/retry", json={}).status_code == 409


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 502])
def test_issue_inconnue_jamais_relancee(channel, admin, failure):
    campaign = create(admin, scheduled_at=iso(seconds=0))
    channel.failures[CHANNEL_ID] = [failure]
    run(), run()
    assert get(admin, campaign)["status"] == "UNCERTAIN"
    assert channel.calls.count(CHANNEL_ID) == 1
    url = f"{BASE}/{campaign['id']}"
    assert admin.post(f"{url}/retry", json={}).status_code == 409
    body = admin.post(f"{url}/confirm-published", json={"telegram_message_id": 42}).json()
    assert body["status"] == "SENT" and body["telegram_message_id"] == 42


def test_uncertain_relance_apres_confirmation(channel, admin):
    campaign = create(admin, scheduled_at=iso(seconds=0))
    channel.failures[CHANNEL_ID] = [httpx.ReadTimeout]
    run()
    assert admin.post(f"{BASE}/{campaign['id']}/retry",
                      json={"confirmed_not_published": True}).status_code == 200
    run()
    assert get(admin, campaign)["status"] == "SENT"


def test_doublons(channel, admin):
    create(admin, "Même annonce", scheduled_at=iso(hours=1))
    twin = {"title": "t", "content": "Même   annonce", "scheduled_at": iso(hours=2)}
    assert admin.post(BASE, json=twin).status_code == 409
    with SessionLocal() as db:
        db.query(MarketingCampaign).update({"status": "SENT", "sent_at": datetime.now(timezone.utc)})
        db.commit()
    assert admin.post(BASE, json=twin).status_code == 409     # publié il y a < 24 h
    assert admin.post(BASE, json={**twin, "scheduled_at": iso(days=2)}).status_code == 201


def test_deux_workers_concurrents(channel, admin):
    campaign = create(admin, scheduled_at=iso(seconds=0))

    # Ligne verrouillée par une autre instance : elle est sautée sans attendre.
    with SessionLocal() as other, SessionLocal() as db:
        other.query(MarketingCampaign).with_for_update().all()
        assert engine.claim_next(db) is None
        other.rollback()

    for _ in range(3):
        create(admin, scheduled_at=iso(seconds=0))

    async def both():
        with SessionLocal() as first, SessionLocal() as second:
            return await asyncio.gather(engine.run_due(first), engine.run_due(second))

    assert sum(asyncio.run(both())) == 4
    assert len(channel.sent) == 4 == len({text for _, text in channel.sent})
    assert get(admin, campaign)["attempt_count"] == 1


def test_annulee_jamais_publiee(channel, admin):
    campaign = create(admin, scheduled_at=iso(seconds=0))
    assert admin.post(f"{BASE}/{campaign['id']}/cancel").json()["status"] == "CANCELLED"
    assert run() == 0 and channel.sent == []


def test_modification(channel, admin):
    campaign = create(admin, scheduled_at=iso(hours=1))
    url = f"{BASE}/{campaign['id']}"
    assert admin.patch(url, json={"content": "corrigé"}).json()["content"] == "corrigé"
    assert admin.patch(url, json={"content": "😀" * 2049}).status_code == 422
    assert admin.patch(url, json={"status": "SENT"}).status_code == 422
    update_row(campaign["id"], status="SENDING")
    assert admin.patch(url, json={"content": "trop tard"}).status_code == 409


@pytest.mark.parametrize("role", ["ELEVE", "ENSEIGNANT"])
def test_permissions(channel, author_id, role):
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=author_id, role=role)
    try:
        client = TestClient(app)
        some = uuid.uuid4()
        for method, path in [
            ("get", ""), ("post", ""), ("get", f"/{some}"), ("patch", f"/{some}"),
            ("post", f"/{some}/generate"), ("post", f"/{some}/schedule"),
            ("post", f"/{some}/cancel"), ("post", f"/{some}/retry"),
            ("post", f"/{some}/confirm-published"), ("get", "/engine/status"),
            ("post", "/channel/verify"), ("post", "/channel/test"),
        ]:
            response = client.request(method, BASE + path, json={"title": "t"})
            assert response.status_code == 403, (path, response.text)
    finally:
        app.dependency_overrides.clear()
    assert TestClient(app).get(BASE).status_code in (401, 403)
    assert channel.calls == []


def test_redemarrage(channel, admin, monkeypatch):
    overdue = create(admin, scheduled_at=iso(seconds=0))
    interrupted = create(admin, scheduled_at=iso(seconds=0))
    ancient = create(admin, scheduled_at=iso(seconds=0))
    now = datetime.now(timezone.utc)
    update_row(overdue["id"], scheduled_at=now - timedelta(hours=2))
    update_row(interrupted["id"], status="SENDING", claimed_at=now - timedelta(minutes=10))
    update_row(ancient["id"], scheduled_at=now - timedelta(days=2))
    monkeypatch.setattr(engine, "WORKER_INTERVAL_SECONDS", 0.05)

    async def restart():
        stop = asyncio.Event()
        task = asyncio.create_task(engine.run_worker(SessionLocal, stop))
        await asyncio.sleep(0.5)
        assert engine.worker_state["running"]
        stop.set()
        await asyncio.wait_for(task, 2)

    asyncio.run(restart())
    assert not engine.worker_state["running"]
    assert [get(admin, c)["status"] for c in (overdue, interrupted, ancient)] == [
        "SENT", "UNCERTAIN", "FAILED"]
    assert len(channel.sent) == 1


def test_arret_pendant_un_envoi(channel, admin, monkeypatch):
    campaign = create(admin, scheduled_at=iso(seconds=0))

    async def hang(*_, **__):
        await asyncio.sleep(60)

    monkeypatch.setattr(tg.telegram_marketing_service, "send_message", hang)

    async def shutdown():
        with SessionLocal() as db:
            task = asyncio.create_task(engine.run_due(db))
            await asyncio.sleep(0.5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(shutdown())
    assert get(admin, campaign)["status"] == "UNCERTAIN"


def test_telegram_non_configure(channel, admin, monkeypatch):
    monkeypatch.setattr(tg.settings, "TELEGRAM_BOT_TOKEN", "")
    campaign = create(admin, scheduled_at=iso(seconds=0))
    run()
    body = get(admin, campaign)
    assert body["status"] == "FAILED" and "not configured" in body["last_error"]
    assert admin.post(f"{BASE}/channel/verify").status_code == 502


def test_destination_non_autorisee(channel, admin):
    response = admin.post(BASE, json={"title": "t", "destination": "@ailleurs"})
    assert response.status_code == 403
    campaign = create(admin, scheduled_at=iso(seconds=0))
    update_row(campaign["id"], destination="@ailleurs")
    run()
    assert get(admin, campaign)["status"] == "FAILED" and channel.calls == []


@pytest.mark.parametrize("member", [
    {"status": "member"},
    {"status": "administrator", "can_post_messages": False},
])
def test_bot_sans_droit_de_publier(channel, admin, member):
    channel.member = member
    assert admin.post(f"{BASE}/channel/verify").status_code == 502
    campaign = create(admin, scheduled_at=iso(seconds=0))
    run()
    assert get(admin, campaign)["status"] == "FAILED" and channel.sent == []


def test_verification_test_et_etat(channel, admin):
    body = admin.post(f"{BASE}/channel/verify").json()
    assert body["chat_id"] == CHANNEL_ID and body["can_post_messages"]
    assert channel.sent == []                          # ne publie rien
    assert admin.post(f"{BASE}/channel/test").json()["telegram_message_id"] == 1
    state = admin.get(f"{BASE}/engine/status").json()
    assert state["destination_chat_id"] == CHANNEL_ID and state["mode"] == "AUTOMATIC"


def ai(monkeypatch, text):
    fake = LLM()

    async def answer(messages, **_):
        fake.prompts.append(messages)
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=text))])

    fake.create = answer
    monkeypatch.setattr(marketing_ai_service, "client", fake)
    return fake


def test_generation_avec_le_catalogue_reel(channel, admin, monkeypatch):
    llm = ai(monkeypatch, "**Nouveaux cours** disponibles. Découvrez-les.")
    campaign = admin.post(BASE, json={"title": "cours"}).json()
    body = admin.post(f"{BASE}/{campaign['id']}/generate", json={"focus": "COURS"}).json()
    assert body["status"] == "DRAFT"
    assert body["content"].startswith("Nouveaux cours disponibles.")
    assert "https://app.gansekou.com" in body["content"]
    data = llm.prompts[0][1]["content"]
    assert "'catalog': [" in data and "'title': 'TEST " in data
    assert "brouillon" not in data
    empty = admin.post(f"{BASE}/{campaign['id']}/generate", json={"focus": "LIVRE"})
    assert empty.status_code == 422


@pytest.mark.parametrize("text", [
    "Seulement 500 FCFA !",
    "Profitez de -50% sur tout",
    "Grande promotion cette semaine",
    "Réussite garantie au Bac",
    "Payez sur https://exemple.test",
])
def test_generation_inventee_refusee(channel, admin, monkeypatch, text):
    ai(monkeypatch, text)
    campaign = admin.post(BASE, json={"title": "cours"}).json()
    response = admin.post(f"{BASE}/{campaign['id']}/generate", json={"focus": "COURS"})
    assert response.status_code == 422, response.text
    assert get(admin, campaign)["content"] is None


def test_generation_premium_prix_reel(channel, admin, monkeypatch):
    with SessionLocal() as db:
        db.add(SubscriptionPlan(code="T-M", name="TEST mensuel", price_xaf=1500,
                                duration_days=30, period="month"))
        db.commit()
    try:
        ai(monkeypatch, "Premium à 1 500 FCFA pour 30 jours.")
        campaign = admin.post(BASE, json={"title": "premium"}).json()
        body = admin.post(f"{BASE}/{campaign['id']}/generate", json={"focus": "PREMIUM"}).json()
        assert "https://app.gansekou.com/subscription" in body["content"]
    finally:
        with SessionLocal() as db:
            db.query(SubscriptionPlan).filter_by(code="T-M").delete()
            db.commit()
