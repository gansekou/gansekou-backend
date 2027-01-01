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

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.marketing_lead import MarketingLead, MarketingTelegramUpdate
from app.services.telegram_marketing_service import telegram_marketing_service


logger = logging.getLogger("uvicorn.error")

KEY = "admin_notification"

# Au-delà, un envoi resté « pending » a été interrompu (redémarrage).
PENDING_EXPIRES_AFTER = timedelta(minutes=3)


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

    _save(update, {"text": text, "recipients": {}, "attempted_at": None})


def delivered(update: MarketingTelegramUpdate | None) -> bool:
    if update is None:
        return False

    recipients = (update.payload or {}).get(KEY, {}).get("recipients", {})

    return bool(recipients) and all(
        state == "sent" for state in recipients.values()
    )


async def deliver(db: Session, lead: MarketingLead) -> bool:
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
    attempted_at = record.get("attempted_at")
    interrupted = (
        attempted_at is not None
        and now - datetime.fromisoformat(attempted_at) > PENDING_EXPIRES_AFTER
    )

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

    record["recipients"] = recipients
    _save(update, record)
    db.commit()

    return delivered(update)
