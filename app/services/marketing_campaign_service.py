"""
Moteur des campagnes automatiques sur le canal Telegram officiel.

Une campagne est réservée (SCHEDULED -> SENDING) et validée en base AVANT
l'envoi. Un envoi dont l'issue est inconnue (coupure, redémarrage) devient
UNCERTAIN et n'est jamais relancé automatiquement.
"""

import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.marketing_campaign import MarketingCampaign, MarketingChannel
from app.services.telegram_marketing_service import (
    TelegramSendError,
    redact_bot_token,
    telegram_marketing_service,
)


logger = logging.getLogger("uvicorn.error")

WORKER_INTERVAL_SECONDS = 15
MAX_PER_TICK = 10
PAUSE_BETWEEN_SENDS_SECONDS = 1
# Au-delà, un SENDING a été interrompu : un envoi dure au plus ~2 minutes.
SENDING_EXPIRES_AFTER = timedelta(minutes=5)
# Une publicité très en retard (panne, moteur désactivé) n'est plus publiée.
MAX_LATENESS = timedelta(hours=24)
MAX_ATTEMPTS = 5
# Limite de Telegram, comptée en unités UTF-16.
MAX_CONTENT_LENGTH = 4096

# État du worker de cette instance, exposé par /engine/status.
worker_state: dict = {"running": False, "last_tick_at": None, "last_error": None}


class ChannelError(RuntimeError):
    pass


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def allowed_destination() -> str:
    return "@" + settings.MARKETING_TELEGRAM_CHANNEL.strip().lstrip("@").lower()


def content_length(content: str) -> int:
    return len(content.encode("utf-16-le")) // 2


def content_hash(content: str | None) -> str | None:
    if not content:
        return None

    return hashlib.sha256(" ".join(content.split()).encode()).hexdigest()


# ============================================================
# CANAL
# ============================================================

async def verify_channel(db: Session) -> dict:
    """
    Résout le canal, vérifie que le bot y est administrateur avec le droit
    de publier, puis enregistre l'identifiant numérique.
    """

    username = allowed_destination()
    bot = await telegram_marketing_service.call_api("getMe")
    chat = await telegram_marketing_service.call_api(
        "getChat", {"chat_id": username}
    )

    if chat.get("type") != "channel":
        raise ChannelError(f"{username} n'est pas un canal Telegram.")

    member = await telegram_marketing_service.call_api(
        "getChatMember", {"chat_id": chat["id"], "user_id": bot["id"]}
    )
    role = member.get("status")

    if role != "creator":
        if role != "administrator":
            raise ChannelError(
                f"Le bot n'est pas administrateur de {username}."
            )

        if not member.get("can_post_messages"):
            raise ChannelError(
                f"Le bot n'a pas le droit de publier sur {username}."
            )

    db.merge(MarketingChannel(
        username=username,
        chat_id=chat["id"],
        title=chat.get("title"),
        verified_at=now_utc(),
    ))
    db.commit()

    return {
        "destination": username,
        "chat_id": chat["id"],
        "title": chat.get("title"),
        "bot_username": bot.get("username"),
        "bot_is_admin": True,
        "can_post_messages": True,
    }


async def channel_chat_id(db: Session) -> int:
    channel = db.get(MarketingChannel, allowed_destination())

    if channel:
        return channel.chat_id

    return (await verify_channel(db))["chat_id"]


async def send_test_message(db: Session) -> dict:
    """Publie réellement un message court sur le canal."""

    chat_id = await channel_chat_id(db)
    db.commit()
    result = await telegram_marketing_service.send_message(
        chat_id,
        "✅ GANSEKOU AI Marketing : test de publication.",
        format_text=False,
    )

    return {
        "ok": True,
        "chat_id": chat_id,
        "telegram_message_id": result.get("result", {}).get("message_id"),
    }


# ============================================================
# PUBLICATION
# ============================================================

def expire_stale(db: Session) -> None:
    """SENDING interrompu -> UNCERTAIN ; échéance trop ancienne -> FAILED."""

    now = now_utc()
    db.execute(
        update(MarketingCampaign)
        .where(
            MarketingCampaign.status == "SENDING",
            MarketingCampaign.claimed_at < now - SENDING_EXPIRES_AFTER,
        )
        .values(
            status="UNCERTAIN",
            last_error=(
                "Envoi interrompu : vérifiez le canal avant toute relance."
            ),
        )
    )
    db.execute(
        update(MarketingCampaign)
        .where(
            MarketingCampaign.status == "SCHEDULED",
            MarketingCampaign.scheduled_at < now - MAX_LATENESS,
        )
        .values(
            status="FAILED",
            last_error="Échéance dépassée de plus de 24 h : non publiée.",
        )
    )
    db.commit()


def claim_next(db: Session) -> MarketingCampaign | None:
    """
    Réserve une campagne échue. SKIP LOCKED : deux workers ou deux
    instances ne peuvent pas réserver la même.
    """

    campaign = (
        db.query(MarketingCampaign)
        .filter(
            MarketingCampaign.status == "SCHEDULED",
            MarketingCampaign.scheduled_at <= func.now(),
        )
        .order_by(MarketingCampaign.scheduled_at)
        .with_for_update(skip_locked=True)
        .first()
    )

    if campaign is None:
        db.commit()
        return None

    campaign.status = "SENDING"
    campaign.claimed_at = now_utc()
    campaign.attempt_count += 1
    campaign.last_error = None
    db.commit()

    return campaign


def _record(db: Session, campaign_id, **values) -> None:
    # UNCERTAIN inclus : un résultat connu tardivement prime.
    db.execute(
        update(MarketingCampaign)
        .where(
            MarketingCampaign.id == campaign_id,
            MarketingCampaign.status.in_(("SENDING", "UNCERTAIN")),
        )
        .values(**values)
    )
    db.commit()


async def publish(db: Session, campaign: MarketingCampaign) -> None:
    """Envoie une campagne réservée et enregistre le résultat."""

    campaign_id, content = campaign.id, campaign.content
    destination = campaign.destination
    sending = False

    try:
        if destination != allowed_destination():
            raise ChannelError(f"Destination non autorisée : {destination}")

        if not content:
            raise ChannelError("Campagne sans contenu.")

        chat_id = await channel_chat_id(db)
        _record(db, campaign_id, destination_chat_id=chat_id)

        sending = True
        result = await telegram_marketing_service.send_message(
            chat_id, content, format_text=False
        )

    except asyncio.CancelledError:
        # Arrêt de l'application en cours de route.
        _record(
            db,
            campaign_id,
            status="UNCERTAIN" if sending else "FAILED",
            last_error="Interrompu par l'arrêt de l'application.",
        )
        raise

    except Exception as exc:
        db.rollback()
        # Erreur inattendue pendant l'envoi : issue inconnue.
        uncertain = sending and (
            not isinstance(exc, TelegramSendError) or exc.delivery_uncertain
        )
        status = "UNCERTAIN" if uncertain else "FAILED"
        error = redact_bot_token(str(exc) or type(exc).__name__)[:1000]
        _record(db, campaign_id, status=status, last_error=error)
        logger.error(
            "[GANSEKOU MARKETING] Campagne %s %s : %s",
            campaign_id, status, error,
        )
        return

    message_id = result.get("result", {}).get("message_id")
    _record(
        db,
        campaign_id,
        status="SENT",
        sent_at=now_utc(),
        telegram_message_id=message_id,
        last_error=None,
    )
    logger.info(
        "[GANSEKOU MARKETING] Campagne %s publiée : message_id=%s",
        campaign_id, message_id,
    )


async def run_due(db: Session, stop: asyncio.Event | None = None) -> int:
    """Publie les campagnes échues. Retourne le nombre traité."""

    expire_stale(db)
    processed = 0

    while processed < MAX_PER_TICK and not (stop and stop.is_set()):
        campaign = claim_next(db)

        if campaign is None:
            break

        await publish(db, campaign)
        processed += 1
        await asyncio.sleep(PAUSE_BETWEEN_SENDS_SECONDS)

    return processed


async def run_worker(session_factory, stop: asyncio.Event) -> None:
    worker_state["running"] = True

    try:
        while not stop.is_set():
            try:
                with session_factory() as db:

                    if settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED:
                        from app.services.marketing_daily_scheduler import (
                            ensure_daily_campaigns,
                        )
                
                        await ensure_daily_campaigns(db)
                
                    await run_due(db, stop)

                worker_state["last_error"] = None
            except Exception as exc:
                # Par exemple : migration pas encore appliquée.
                worker_state["last_error"] = type(exc).__name__
                logger.error(
                    "[GANSEKOU MARKETING] Moteur de campagnes : %s",
                    type(exc).__name__,
                )

            worker_state["last_tick_at"] = now_utc()

            try:
                await asyncio.wait_for(stop.wait(), WORKER_INTERVAL_SECONDS)
            except TimeoutError:
                pass
    finally:
        worker_state["running"] = False
