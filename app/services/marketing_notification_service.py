"""
Suivi des notifications « demande de conseiller ».

L'état est conservé dans marketing_telegram_updates.payload (JSONB),
sur le message qui a ouvert la demande : aucune migration.

Par administrateur :
- pending   : envoi en cours (ou processus interrompu pendant l'envoi) ;
- sent      : accepté par Telegram ;
- failed    : non parti, renvoyé au prochain message du prospect ;
- uncertain : peut-être livré, jamais renvoyé automatiquement.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.marketing_lead import MarketingLead, MarketingTelegramUpdate
from app.services.telegram_marketing_service import telegram_marketing_service


logger = logging.getLogger("uvicorn.error")

KEY = "admin_notification"

# Au-delà, un envoi resté « pending » a été interrompu (redémarrage).
PENDING_EXPIRES_AFTER = timedelta(minutes=3)

# Délais entre deux relances d'une notification non partie, en secondes.
# Le dernier se répète tant que la demande reste ouverte.
RETRY_DELAYS = (30, 60, 120, 300, 900, 1800)
WORKER_INTERVAL_SECONDS = 30


def _save(update: MarketingTelegramUpdate, record: dict) -> None:
    payload = dict(update.payload or {})
    payload[KEY] = record
    update.payload = payload


def latest_request(db: Session, lead: MarketingLead):
    return (
        db.query(MarketingTelegramUpdate)
        .filter(
            MarketingTelegramUpdate.lead_id == lead.id,
            MarketingTelegramUpdate.payload.has_key(KEY),
        )
        .order_by(MarketingTelegramUpdate.received_at.desc())
        .first()
    )


def open_request(update: MarketingTelegramUpdate, text: str) -> None:
    """À valider dans la même transaction que le statut NEEDS_HUMAN."""

    _save(update, {
        "text": text,
        "recipients": {},
        "attempted_at": None,
        "attempts": 0,
        "next_attempt_at": None,
    })


def delivered(update: MarketingTelegramUpdate | None) -> bool:
    if update is None:
        return False

    recipients = (update.payload or {}).get(KEY, {}).get("recipients", {})

    return bool(recipients) and all(
        state == "sent" for state in recipients.values()
    )


def will_retry(update: MarketingTelegramUpdate) -> bool:
    recipients = (update.payload or {}).get(KEY, {}).get("recipients", {})

    return not recipients or "failed" in recipients.values()


def _interrupted(record: dict, now: datetime) -> bool:
    attempted_at = record.get("attempted_at")

    return (
        attempted_at is not None
        and now - datetime.fromisoformat(attempted_at) > PENDING_EXPIRES_AFTER
    )


def _due(record: dict, now: datetime) -> bool:
    states = record.get("recipients", {}).values()

    if "pending" in states:
        return _interrupted(record, now)

    if states and "failed" not in states:
        return False

    next_attempt_at = record.get("next_attempt_at")

    return (
        next_attempt_at is None
        or datetime.fromisoformat(next_attempt_at) <= now
    )


async def retry_due(db: Session) -> None:
    """
    File d'attente persistante : relance les demandes ouvertes dont la
    notification n'est pas partie, sans message du prospect.
    """

    rows = (
        db.query(MarketingLead, MarketingTelegramUpdate)
        .join(
            MarketingTelegramUpdate,
            MarketingTelegramUpdate.lead_id == MarketingLead.id,
        )
        .filter(
            MarketingLead.status == "NEEDS_HUMAN",
            MarketingTelegramUpdate.payload.has_key(KEY),
        )
        .all()
    )
    now = datetime.now(timezone.utc)
    due = {
        lead.id: lead
        for lead, update in rows
        if _due(update.payload[KEY], now)
        and latest_request(db, lead).id == update.id
    }

    for lead in due.values():
        await deliver(db, lead, only_if_due=True)

    db.commit()


async def run_worker(session_factory) -> None:
    while True:
        try:
            with session_factory() as db:
                await retry_due(db)
        except Exception as exc:
            logger.error(
                "[GANSEKOU MARKETING] File de notifications : %s",
                type(exc).__name__,
            )

        await asyncio.sleep(WORKER_INTERVAL_SECONDS)


async def deliver(
    db: Session,
    lead: MarketingLead,
    only_if_due: bool = False,
) -> bool:
    """
    Envoie la dernière demande aux administrateurs qui ne l'ont pas reçue.
    Retourne True seulement si tous les administrateurs l'ont reçue.
    """

    # Verrou sur le prospect : deux messages simultanés ne doivent pas
    # envoyer la même notification.
    db.query(MarketingLead.id).filter(
        MarketingLead.id == lead.id
    ).with_for_update().one()

    update = latest_request(db, lead)

    if update is None:
        db.commit()
        return False

    db.refresh(update)

    record = dict(update.payload[KEY])

    # Relu sous verrou : une autre réplique a pu l'envoyer entre-temps.
    if only_if_due and not _due(record, datetime.now(timezone.utc)):
        db.commit()
        return delivered(update)

    recipients = dict(record.get("recipients", {}))
    admin_ids = telegram_marketing_service.admin_chat_ids()

    if not admin_ids:
        db.commit()
        logger.error(
            "[GANSEKOU MARKETING] Notification non envoyée : aucun "
            "administrateur configuré (update=%s)",
            update.telegram_update_id,
        )
        return False

    now = datetime.now(timezone.utc)
    interrupted = _interrupted(record, now)

    targets = [
        chat_id
        for chat_id in admin_ids
        if recipients.get(chat_id) in (None, "failed")
        or (recipients.get(chat_id) == "pending" and interrupted)
    ]

    if not targets:
        db.commit()
        return delivered(update)

    recipients.update({chat_id: "pending" for chat_id in targets})
    record.update(recipients=recipients, attempted_at=now.isoformat())
    _save(update, record)
    db.commit()

    try:
        outcome = await telegram_marketing_service.notify_marketing_admins(
            record["text"],
            chat_ids=targets,
        )
        results = outcome.get("results", [])
    except Exception as exc:
        logger.error(
            "[GANSEKOU MARKETING] Notification administrateurs : %s",
            type(exc).__name__,
        )
        results = [{"chat_id": c, "sent": False} for c in targets]

    recipients = dict(recipients)

    for item in results:
        if item["sent"]:
            state = "sent"
        elif item.get("uncertain"):
            state = "uncertain"
        else:
            state = "failed"

        recipients[item["chat_id"]] = state

        if state == "sent":
            logger.info(
                "[GANSEKOU MARKETING] Notification administrateur envoyée : "
                "chat_id=%s, update=%s",
                item["chat_id"], update.telegram_update_id,
            )
        else:
            logger.error(
                "[GANSEKOU MARKETING] Notification administrateur %s : "
                "chat_id=%s, update=%s",
                "INCERTAINE" if state == "uncertain" else "ÉCHOUÉE",
                item["chat_id"], update.telegram_update_id,
            )

    attempts = record.get("attempts", 0) + 1
    delay = RETRY_DELAYS[min(attempts, len(RETRY_DELAYS)) - 1]
    record.update(
        recipients=recipients,
        attempts=attempts,
        next_attempt_at=(
            datetime.now(timezone.utc) + timedelta(seconds=delay)
        ).isoformat(),
    )
    _save(update, record)
    db.commit()

    return delivered(update)
