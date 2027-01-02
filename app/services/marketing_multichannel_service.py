"""Automatic publication adapters and worker for GANSEKOU campaigns.

Provider delivery is recorded per destination. Network failures after a send
request are UNCERTAIN and are never blindly retried to avoid duplicate posts.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.marketing_publication import MarketingConsent, MarketingPublication
from app.models.marketing_campaign import MarketingChannel
from app.services.telegram_marketing_service import telegram_marketing_service


logger = logging.getLogger("uvicorn.error")
GRAPH_BASE_URL = "https://graph.facebook.com"
POLL_SECONDS = 10
BATCH_SIZE = 10
STALE_AFTER = timedelta(minutes=5)


class PublicationValidationError(RuntimeError):
    """A publication cannot be sent because its data or configuration is invalid."""


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def channel_enabled(channel: str) -> bool:
    return {
        "TELEGRAM": settings.MARKETING_TELEGRAM_ENABLED,
        "FACEBOOK": settings.MARKETING_FACEBOOK_ENABLED,
        "INSTAGRAM": settings.MARKETING_INSTAGRAM_ENABLED,
        "WHATSAPP": settings.MARKETING_WHATSAPP_ENABLED,
    }.get(channel, False)


def whatsapp_marketing_consent(db: Session, recipient: str) -> bool:
    latest = (
        db.query(MarketingConsent)
        .filter(
            MarketingConsent.channel == "WHATSAPP",
            MarketingConsent.external_user_id == recipient,
            MarketingConsent.purpose == "MARKETING",
        )
        .order_by(MarketingConsent.captured_at.desc(), MarketingConsent.id.desc())
        .first()
    )
    return bool(latest and latest.status == "GRANTED")


class MultichannelPublisher:
    async def _meta_request(self, method: str, path: str, **kwargs) -> dict:
        version = settings.WHATSAPP_CLOUD_API_VERSION.strip()
        url = f"{GRAPH_BASE_URL}/{version}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {settings.META_PAGE_ACCESS_TOKEN}",
        }
        async with httpx.AsyncClient(timeout=35.0) as client:
            response = await client.request(method, url, headers=headers, **kwargs)
            response.raise_for_status()
            return response.json()

    async def publish(self, db: Session, item: MarketingPublication) -> dict:
        channel = item.channel
        if not channel_enabled(channel):
            raise PublicationValidationError(f"Publication {channel} désactivée.")
        if not item.content.strip():
            raise PublicationValidationError("Publication sans texte.")

        if channel == "TELEGRAM":
            channel_row = db.get(MarketingChannel, item.destination or "")
            if not channel_row:
                raise PublicationValidationError(
                    "Canal Telegram non vérifié : vérifiez le canal avant publication."
                )
            result = await telegram_marketing_service.send_message(
                channel_row.chat_id, item.content, format_text=False,
            )
            return {
                "provider_id": str(result.get("result", {}).get("message_id") or ""),
                "response": result,
            }

        if channel == "FACEBOOK":
            if not settings.META_PAGE_ID or not settings.META_PAGE_ACCESS_TOKEN:
                raise PublicationValidationError("Page Facebook non configurée.")
            result = await self._meta_request(
                "POST", f"{settings.META_PAGE_ID}/feed",
                data={"message": item.content},
            )
            return {"provider_id": result.get("id"), "response": result}

        if channel == "INSTAGRAM":
            if not settings.META_PAGE_ID or not settings.META_PAGE_ACCESS_TOKEN:
                raise PublicationValidationError("Page Meta non configurée.")
            if not item.media_url:
                raise PublicationValidationError(
                    "Instagram Feed exige une image ou vidéo publique accessible par Meta."
                )
            page = await self._meta_request(
                "GET", settings.META_PAGE_ID,
                params={"fields": "instagram_business_account"},
            )
            ig_account = (page.get("instagram_business_account") or {}).get("id")
            if not ig_account:
                raise PublicationValidationError(
                    "Aucun compte Instagram professionnel n'est lié à la Page."
                )
            media_payload = {
                "caption": item.content,
                "image_url": item.media_url,
            }
            if (item.media_type or "IMAGE").upper() == "VIDEO":
                media_payload["media_type"] = "VIDEO"
                media_payload["video_url"] = media_payload.pop("image_url")
            elif (item.media_type or "IMAGE").upper() != "IMAGE":
                raise PublicationValidationError(
                    "Instagram accepte ici uniquement les médias IMAGE ou VIDEO."
                )
            container = await self._meta_request(
                "POST", f"{ig_account}/media", data=media_payload,
            )
            creation_id = container.get("id")
            if not creation_id:
                raise RuntimeError("Meta n'a pas retourné d'identifiant de média.")
            published = await self._meta_request(
                "POST", f"{ig_account}/media_publish",
                data={"creation_id": creation_id},
            )
            return {
                "provider_id": published.get("id"),
                "response": {"container": container, "published": published},
            }

        if channel == "WHATSAPP":
            if not settings.WHATSAPP_CLOUD_API_ACCESS_TOKEN or not settings.WHATSAPP_CLOUD_API_PHONE_NUMBER_ID:
                raise PublicationValidationError("WhatsApp Cloud API non configurée.")
            if not item.destination:
                raise PublicationValidationError("Destinataire WhatsApp manquant.")
            if not whatsapp_marketing_consent(db, item.destination):
                raise PublicationValidationError(
                    "Aucun consentement marketing WhatsApp actif pour ce destinataire."
                )
            template_name = settings.MARKETING_WHATSAPP_TEMPLATE_NAME.strip()
            if not settings.MARKETING_WHATSAPP_TEMPLATE_BODY_VARIABLE:
                raise PublicationValidationError(
                    "Le modèle WhatsApp doit être configuré avec un paramètre de corps {{1}}."
                )
            if not template_name:
                raise PublicationValidationError(
                    "Aucun modèle WhatsApp marketing approuvé n'est configuré."
                )
            version = settings.WHATSAPP_CLOUD_API_VERSION.strip()
            url = (
                f"{GRAPH_BASE_URL}/{version}/"
                f"{settings.WHATSAPP_CLOUD_API_PHONE_NUMBER_ID}/messages"
            )
            payload = {
                "messaging_product": "whatsapp",
                "to": item.destination,
                "type": "template",
                "template": {
                    "name": template_name,
                    "language": {"code": settings.MARKETING_WHATSAPP_TEMPLATE_LANGUAGE},
                    "components": [{
                        "type": "body",
                        "parameters": [{"type": "text", "text": item.content[:1024]}],
                    }],
                },
            }
            headers = {
                "Authorization": f"Bearer {settings.WHATSAPP_CLOUD_API_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            }
            async with httpx.AsyncClient(timeout=35.0) as client:
                response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                result = response.json()
            messages = result.get("messages") or []
            return {
                "provider_id": messages[0].get("id") if messages else None,
                "response": result,
            }

        raise PublicationValidationError(f"Canal non pris en charge : {channel}")


publisher = MultichannelPublisher()


def _claim(db: Session) -> MarketingPublication | None:
    item = (
        db.query(MarketingPublication)
        .filter(
            MarketingPublication.status == "SCHEDULED",
            MarketingPublication.scheduled_at <= func.now(),
        )
        .order_by(MarketingPublication.scheduled_at)
        .with_for_update(skip_locked=True)
        .first()
    )
    if item is None:
        db.commit()
        return None
    item.status = "PUBLISHING"
    item.claimed_at = now_utc()
    item.attempt_count += 1
    item.last_error = None
    db.commit()
    db.refresh(item)
    return item


def _save_result(db: Session, publication_id, **values) -> None:
    db.execute(
        update(MarketingPublication)
        .where(
            MarketingPublication.id == publication_id,
            MarketingPublication.status.in_(("PUBLISHING", "UNCERTAIN")),
        )
        .values(**values)
    )
    db.commit()


async def process_due(db: Session) -> int:
    now = now_utc()
    db.execute(
        update(MarketingPublication)
        .where(
            MarketingPublication.status == "PUBLISHING",
            MarketingPublication.claimed_at < now - STALE_AFTER,
        )
        .values(
            status="UNCERTAIN",
            last_error="Envoi interrompu : résultat à vérifier chez le fournisseur.",
        )
    )
    db.commit()

    processed = 0
    for _ in range(BATCH_SIZE):
        item = _claim(db)
        if item is None:
            break
        publication_id = item.id
        try:
            result = await publisher.publish(db, item)
        except PublicationValidationError as exc:
            _save_result(
                db, publication_id, status="FAILED", last_error=str(exc)[:1000],
            )
        except asyncio.CancelledError:
            _save_result(
                db, publication_id, status="UNCERTAIN",
                last_error="Worker arrêté pendant la publication.",
            )
            raise
        except Exception as exc:
            # Une erreur réseau après l'appel fournisseur ne prouve pas
            # que le fournisseur n'a pas publié : ne pas relancer automatiquement.
            logger.exception("[GANSEKOU MARKETING] Publication %s", publication_id)
            _save_result(
                db, publication_id, status="UNCERTAIN",
                last_error=(str(exc) or type(exc).__name__)[:1000],
            )
        else:
            provider_id = result.get("provider_id")
            if not provider_id:
                _save_result(
                    db, publication_id, status="UNCERTAIN",
                    provider_response=result.get("response"),
                    last_error="Le fournisseur n'a pas retourné d'identifiant vérifiable.",
                )
            else:
                _save_result(
                    db, publication_id, status="PUBLISHED",
                    published_at=now_utc(),
                    provider_publication_id=str(provider_id),
                    provider_response=result.get("response"),
                    last_error=None,
                )
        processed += 1
    return processed


async def run_worker(session_factory, stop_event: asyncio.Event) -> None:
    logger.info("[GANSEKOU MARKETING] Worker multicanal démarré.")
    while not stop_event.is_set():
        try:
            with session_factory() as db:
                await process_due(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[GANSEKOU MARKETING] Erreur worker multicanal.")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            pass
