"""
Conversations Telegram bout en bout : vrai webhook, vrai PostgreSQL.
Telegram et le fournisseur IA sont remplacés par des doublures.

    docker run -d --name mk-pg -p 55432:5432 -e POSTGRES_PASSWORD=test postgres:16
    uv run --python 3.13 --with-requirements requirements.txt --with pytest \
        pytest tests -q
"""

import itertools
import json
import os
import uuid
from types import SimpleNamespace

os.environ.update(
    DATABASE_URL=os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql://postgres:test@localhost:55432/postgres",
    ),
    R2_ACCOUNT_ID="x", R2_BUCKET_NAME="x", R2_ACCESS_KEY_ID="x",
    R2_SECRET_ACCESS_KEY="x", R2_ENDPOINT="http://localhost",
    TELEGRAM_BOT_TOKEN="123:SECRET-TOKEN",
    TELEGRAM_WEBHOOK_SECRET="hook",
    MARKETING_ADMIN_TELEGRAM_CHAT_IDS="900",
    MARKETING_TELEGRAM_ENABLED="true",
    MARKETING_AI_ENABLED="true",
    MARKETING_AI_API_KEY="test",
)

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.security import get_current_user
from app.database.base import Base
from app.database.session import SessionLocal, engine
from app.main import app
from app.models import (
    Content, ContentTranslation, Level, MarketingAction, MarketingLead,
    MarketingTelegramUpdate, Subject, User,
)
from app.services import marketing_notification_service as notifications
from app.services import telegram_marketing_service as tg
from app.services.marketing_ai_service import marketing_ai_service
from app.services.marketing_context_service import build_context

WEBHOOK = "/api/v1/marketing/telegram/webhook"
ADMIN = 900
ids = itertools.count(1)


class Telegram:
    def __init__(self):
        self.sent = []          # (chat_id, texte) acceptés
        self.calls = []         # chat_id de chaque requête
        self.failures = {}      # chat_id -> liste d'exceptions ou de statuts

    def handle(self, request):
        body = json.loads(request.content)
        chat = int(body["chat_id"])
        self.calls.append(chat)
        queue = self.failures.get(chat)
        if queue:
            failure = queue.pop(0)
            if isinstance(failure, int):
                return httpx.Response(failure, json={"ok": False, "parameters": {"retry_after": 1}})
            raise failure("", request=request)
        self.sent.append((chat, body["text"]))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})

    def to(self, chat):
        return [text for c, text in self.sent if c == chat]


class LLM:
    """Enregistre ce que l'IA reçoit ; ne juge pas ce qu'un vrai modèle écrit."""

    def __init__(self):
        self.prompts = []
        self.chat = SimpleNamespace(completions=self)

    async def create(self, messages, **_):
        self.prompts.append(messages)
        reply = SimpleNamespace(content="Réponse IA")
        return SimpleNamespace(choices=[SimpleNamespace(message=reply)])

    def data(self):
        return self.prompts[-1][1]["content"]


def seed(db):
    author = User(id=uuid.uuid4(), role="ADMIN", email="a@test.invalid")
    for column in User.__table__.columns:
        if not column.nullable and column.default is None and column.server_default is None \
                and getattr(author, column.key) is None:
            setattr(author, column.key, "x")
    db.add(author)
    levels = {}
    for order, name in enumerate(["6 EME", "5 EME", "4 EME", "TLE C", "TLE D", "AUCUN"]):
        levels[name] = Level(name_fr=name, name_en=name, order_index=order)
        db.add(levels[name])
    db.flush()
    subjects = {}
    for name in ["Mathématiques", "Physique", "Informatique"]:
        subjects[name] = Subject(level_id=levels["AUCUN"].id, name_fr=name, name_en=name)
        db.add(subjects[name])
    db.flush()
    for title, subject, level, status in [
        ("TEST maths 6e", "Mathématiques", "6 EME", "APPROVED"),
        ("TEST maths 5e", "Mathématiques", "5 EME", "APPROVED"),
        ("TEST maths 4e sans niveau enregistré", "Mathématiques", None, "APPROVED"),
        ("TEST maths Tle C", "Mathématiques", "TLE C", "APPROVED"),
        ("TEST maths Tle D", "Mathématiques", "TLE D", "APPROVED"),
        ("TEST maths niveau inconnu", "Mathématiques", "AUCUN", "APPROVED"),
        ("TEST maths brouillon Tle C", "Mathématiques", "TLE C", "PENDING"),
        ("TEST physique Tle C", "Physique", "TLE C", "APPROVED"),
    ]:
        content = Content(author_id=author.id, subject_id=subjects[subject].id,
                          content_type="COURS", status=status)
        content.translations.append(ContentTranslation(language="fr", title=title))
        if level:
            content.levels.append(levels[level])
        db.add(content)
    db.commit()
    return author.id


@pytest.fixture(scope="session")
def author_id():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        return seed(db)


@pytest.fixture
def telegram(monkeypatch, author_id):
    fake = Telegram()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        tg.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(fake.handle), **kw),
    )
    monkeypatch.setattr(tg, "BACKOFF_SECONDS", (0, 0))
    return fake


@pytest.fixture
def llm(monkeypatch):
    fake = LLM()
    monkeypatch.setattr(marketing_ai_service, "client", fake)
    return fake


class Prospect:
    def __init__(self):
        self.id = 1000 + next(ids)
        self.client = TestClient(app)

    def says(self, text):
        response = self.client.post(
            WEBHOOK,
            headers={"X-Telegram-Bot-Api-Secret-Token": "hook"},
            json={"update_id": next(ids), "message": {
                "message_id": next(ids), "text": text,
                "chat": {"id": self.id, "type": "private"},
                "from": {"id": self.id, "language_code": "fr"},
            }},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def status(self):
        with SessionLocal() as db:
            return db.query(MarketingLead).filter_by(telegram_user_id=self.id).one().status

    def delivery(self):
        with SessionLocal() as db:
            update = (db.query(MarketingTelegramUpdate)
                      .filter(MarketingTelegramUpdate.telegram_user_id == self.id,
                              MarketingTelegramUpdate.payload.has_key(notifications.KEY))
                      .order_by(MarketingTelegramUpdate.received_at.desc()).first())
            return update.payload[notifications.KEY]["recipients"]


def test_conversation_bac_c_puis_conseiller(telegram, llm):
    p = Prospect()

    p.says("Je souhaite préparer mon Bac C.")
    for expected in ["'examen': 'Baccalauréat'", "'serie': 'C'",
                     "'niveau': 'Terminale C'", "'objectif': 'Préparation : Baccalauréat'"]:
        assert expected in llm.data()

    p.says("Mathématiques.")
    data = llm.data()
    assert "'niveau': 'Terminale C'" in data and "'matieres': ['Mathématiques']" in data
    assert "TEST maths Tle C" in data and "TEST maths niveau inconnu" in data
    assert data.index("TEST maths Tle C") < data.index("TEST maths niveau inconnu")
    assert "'level_match': 'NIVEAU_NON_RENSEIGNE'" in data
    # Titres entiers : les identifiants aléatoires contiennent « 4e », « 5e »…
    for wrong in ["maths 6e", "maths 5e", "maths 4e", "maths Tle D",
                  "brouillon", "physique Tle C"]:
        assert f"TEST {wrong}" not in data

    p.says("Je préfère un conseiller.")
    assert p.status() == "NEEDS_HUMAN"
    [notice] = telegram.to(ADMIN)
    assert "Profil : Terminale C, Mathématiques" in notice and "\\n" not in notice
    assert "a été transmise" in telegram.to(p.id)[-1]


def test_changement_de_sujet_et_retour_apres_plusieurs_messages(telegram, llm):
    p = Prospect()
    p.says("Je souhaite préparer mon Bac C.")
    p.says("Mathématiques.")
    p.says("Et la physique ?")
    catalog = llm.data().split("'catalog':")[1]
    assert "TEST physique Tle C" in catalog and "maths" not in catalog

    for i in range(15):   # au-delà de l'historique envoyé à l'IA
        p.says(f"merci {i}")
    p.says("Revenons aux maths")
    assert "'niveau': 'Terminale C'" in llm.data()
    assert "TEST maths Tle C" in llm.data()


def test_ressource_inexistante(telegram, llm):
    p = Prospect()
    p.says("Je suis en terminale C, avez-vous de l'informatique ?")
    assert "'catalog': []" in llm.data()
    p.says("Des cours d'allemand ?")
    assert "'catalog': []" in llm.data()


def test_oui_apres_proposition_de_conseiller(telegram, llm, monkeypatch):
    p = Prospect()

    async def offer(messages, **_):
        reply = SimpleNamespace(content="Souhaitez-vous que je vous mette en relation avec un conseiller pour vérifier ?")
        return SimpleNamespace(choices=[SimpleNamespace(message=reply)])

    monkeypatch.setattr(llm, "create", offer)
    p.says("Avez-vous de la robotique ?")
    p.says("oui")
    assert p.status() == "NEEDS_HUMAN" and len(telegram.to(ADMIN)) == 1


def test_retry_reseau(telegram, llm):
    p = Prospect()
    telegram.failures[ADMIN] = [httpx.ConnectError, httpx.ConnectTimeout]
    p.says("Je préfère un conseiller")
    assert telegram.calls.count(ADMIN) == 3 and len(telegram.to(ADMIN)) == 1
    assert "a été transmise" in telegram.to(p.id)[-1]


def test_429_est_retente(telegram, llm, monkeypatch):
    telegram.failures[ADMIN] = [429]
    Prospect().says("Je préfère un conseiller")
    assert telegram.calls.count(ADMIN) == 2 and len(telegram.to(ADMIN)) == 1


def test_echec_puis_renvoi_sans_doublon(telegram, llm):
    p = Prospect()
    telegram.failures[ADMIN] = [httpx.ConnectError] * 3
    p.says("Je préfère un conseiller")
    assert telegram.to(ADMIN) == [] and p.delivery() == {"900": "failed"}
    assert "ne peux pas confirmer" in telegram.to(p.id)[-1]

    p.says("bonjour")               # n'importe quel message relance
    assert len(telegram.to(ADMIN)) == 1 and p.delivery() == {"900": "sent"}
    p.says("Je préfère un conseiller")
    p.says("encore un conseiller svp")
    assert len(telegram.to(ADMIN)) == 1


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.RemoteProtocolError, 502])
def test_livraison_incertaine_jamais_renvoyee(telegram, llm, failure):
    p = Prospect()
    telegram.failures[ADMIN] = [failure]
    p.says("Je préfère un conseiller")
    p.says("bonjour")
    assert telegram.calls.count(ADMIN) == 1 and p.delivery() == {"900": "uncertain"}
    assert "a été transmise" not in " ".join(telegram.to(p.id))


def test_plusieurs_admins_seul_le_manquant_est_relance(telegram, llm, monkeypatch):
    monkeypatch.setattr(tg.settings, "MARKETING_ADMIN_TELEGRAM_CHAT_IDS", "900,901")
    p = Prospect()
    telegram.failures[901] = [httpx.ConnectError] * 3
    p.says("Je préfère un conseiller")
    p.says("bonjour")
    assert len(telegram.to(900)) == 1 and len(telegram.to(901)) == 1


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout, 400])
def test_action_approuvee_en_echec(telegram, author_id, failure):
    telegram.failures[555] = [failure] * 3
    with SessionLocal() as db:
        action = MarketingAction(message_text="annonce", target_chat_id=555)
        db.add(action)
        db.commit()
        action_id = action.id
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=author_id, role="ADMIN")
    try:
        body = TestClient(app).post(f"/api/v1/marketing/actions/{action_id}/approve").json()
    finally:
        app.dependency_overrides.clear()
    assert body["status"] == "FAILED" and body["error_message"]
    assert "SECRET-TOKEN" not in body["error_message"]


def test_jeton_absent_des_logs_et_des_traces(telegram, llm, caplog):
    import asyncio, logging, traceback
    caplog.set_level(logging.DEBUG)
    telegram.failures[555] = [400]
    try:
        asyncio.run(tg.telegram_marketing_service.send_message(555, "x"))
    except RuntimeError as exc:
        trace = "".join(traceback.format_exception(exc))
    asyncio.run(tg.telegram_marketing_service.send_message(555, "x"))
    assert "SECRET-TOKEN" not in trace + caplog.text
    assert "/bot<masqué>" in caplog.text


@pytest.mark.parametrize("messages,level,exam", [
    (["Je souhaite préparer mon Bac C."], "Terminale C", "Baccalauréat"),
    (["tle d"], "Terminale D", None),
    (["Je passe le probatoire D"], "Première D", "Probatoire"),
    (["je prépare le BEPC"], "3ème", "BEPC"),
    (["Je prépare le bac", "C"], "Terminale C", "Baccalauréat"),
    (["Bac C", "en fait c'est pour mon frère en 6e"], "6ème", None),
    (["je ne suis pas en terminale, je suis en 3ème"], "3ème", None),
    (["c'est ma première fois, une seconde"], None, None),
    (["la première d'entre elles"], None, None),
])
def test_deductions(messages, level, exam):
    context = build_context(messages)
    assert (context.level_label, context.exam) == (level, exam)


@pytest.mark.parametrize("message", [
    "je ne veux pas de conseiller", "pas besoin d'un conseiller", "bonjour",
])
def test_pas_de_transfert(message):
    from app.api.routes.marketing import marketing_asks_for_advisor
    assert not marketing_asks_for_advisor(message)


@pytest.mark.parametrize("message", [
    "Je préfère un conseiller.", "un conseiller svp",
    "je n'y arrive pas je veux un conseiller",
])
def test_demande_de_conseiller(message):
    from app.api.routes.marketing import marketing_asks_for_advisor
    assert marketing_asks_for_advisor(message)


def test_contexte_sauvegarde_et_repris_sans_relire_l_historique(telegram, llm):
    p = Prospect()
    p.says("Je souhaite préparer mon Bac C.")
    with SessionLocal() as db:
        update = (db.query(MarketingTelegramUpdate)
                  .filter_by(telegram_user_id=p.id).one())
        assert update.payload["prospect_context"]["series"] == "C"
        # Le texte d'origine n'est plus lisible : seul l'état sauvegardé compte.
        update.message_text = "…"
        db.commit()
    engine.dispose()
    p.says("Mathématiques.")
    assert "'niveau': 'Terminale C'" in llm.data()


def test_catalog_respecte_la_classe(telegram, llm):
    p = Prospect()
    p.says("Je souhaite préparer mon Bac C.")
    p.says("Mathématiques.")
    p.says("/catalog")
    reply = telegram.to(p.id)[-1]
    confirmed, unknown = reply.split("Niveau non renseigné")
    assert "TEST maths Tle C" in confirmed
    assert "TEST maths niveau inconnu" in unknown
    for wrong in ["6e", "5e", "4e", "Tle D", "brouillon"]:
        assert f"TEST maths {wrong}" not in reply


def test_connaissances_transmises(telegram, llm):
    p = Prospect()
    p.says("Je prépare le Bac C")
    data = llm.data()
    assert "structure_educative" in data and "regles_d_acces" in data
    assert "'Mathématiques': {'COURS': 1}" in data
    assert "AUCUN" not in data.split("'catalog':")[0]


def test_file_d_attente_sans_message_du_prospect(telegram, llm):
    import asyncio

    def run():
        with SessionLocal() as db:
            asyncio.run(notifications.retry_due(db))

    def make_due():
        with SessionLocal() as db:
            u = (db.query(MarketingTelegramUpdate)
                 .filter(MarketingTelegramUpdate.telegram_user_id == p.id,
                         MarketingTelegramUpdate.payload.has_key(notifications.KEY)).one())
            record = {**u.payload[notifications.KEY], "next_attempt_at": None}
            u.payload = {**u.payload, notifications.KEY: record}
            db.commit()

    with SessionLocal() as db:   # demandes laissées par les autres tests
        db.query(MarketingLead).update({"status": "RESOLVED"})
        db.commit()

    p = Prospect()
    telegram.failures[ADMIN] = [httpx.ConnectError] * 6
    p.says("Je préfère un conseiller")
    assert "renvoyée automatiquement" in telegram.to(p.id)[-1]

    run()                                   # pas encore l'heure
    assert telegram.calls.count(ADMIN) == 3
    make_due(); run()                       # échoue encore
    assert telegram.calls.count(ADMIN) == 6 and p.delivery() == {"900": "failed"}
    make_due(); run(); run()                # réussit, une seule fois
    assert len(telegram.to(ADMIN)) == 1 and p.delivery() == {"900": "sent"}


def test_file_d_attente_ignore_les_demandes_prises_en_charge(telegram, llm):
    import asyncio
    p = Prospect()
    telegram.failures[ADMIN] = [httpx.ConnectError] * 3
    p.says("Je préfère un conseiller")
    with SessionLocal() as db:
        db.query(MarketingLead).update({"status": "RESOLVED"})
        db.commit()
        asyncio.run(notifications.retry_due(db))
    assert telegram.to(ADMIN) == []
