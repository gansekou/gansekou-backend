"""Automatic publication adapters and worker for GANSEKOU campaigns.

Provider delivery is recorded per destination. Network failures after a send
request are UNCERTAIN and are never blindly retried to avoid duplicate posts.
"""

import asyncio
import logging
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.marketing_publication import MarketingConsent, MarketingPublication
from app.models.marketing_campaign import MarketingCampaign, MarketingChannel
from app.services.telegram_marketing_service import TelegramSendError, telegram_marketing_service


logger = logging.getLogger("uvicorn.error")
GRAPH_BASE_URL = "https://graph.facebook.com"
POLL_SECONDS = 10
METRICS_POLL_SECONDS = 3600
BATCH_SIZE = 10
STALE_AFTER = timedelta(minutes=5)

# Facebook Page : trois publications quotidiennes, heure locale de Douala.
# Telegram conserve indépendamment ses cinq créneaux historiques.
from zoneinfo import ZoneInfo

DOUALA_TZ = ZoneInfo("Africa/Douala")
FACEBOOK_DAILY_SLOTS = frozenset({(6, 30), (12, 30), (19, 30)})


def is_facebook_daily_slot(scheduled_at: datetime) -> bool:
    local_time = scheduled_at.astimezone(DOUALA_TZ)
    return (local_time.hour, local_time.minute) in FACEBOOK_DAILY_SLOTS


class PublicationValidationError(RuntimeError):
    """A publication cannot be sent because its data or configuration is invalid."""


def is_public_jpeg_url(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and parsed.path.lower().endswith((".jpg", ".jpeg"))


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
                    "Instagram Feed exige une image publique accessible par Meta."
                )
            current_time = now_utc()
            recent_count = db.query(func.count(MarketingPublication.id)).filter(
                MarketingPublication.channel == "INSTAGRAM",
                or_(
                    and_(
                        MarketingPublication.status == "PUBLISHED",
                        MarketingPublication.published_at >= current_time - timedelta(hours=24),
                    ),
                    and_(
                        MarketingPublication.status.in_(("PUBLISHING", "SCHEDULED")),
                        MarketingPublication.scheduled_at >= current_time,
                        MarketingPublication.scheduled_at <= current_time + timedelta(hours=24),
                    ),
                ),
            ).scalar() or 0
            if recent_count >= 100:
                raise PublicationValidationError(
                    "Limite Instagram de 100 publications API sur 24 h atteinte."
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
            if (item.media_type or "IMAGE").upper() != "IMAGE":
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
        parent_campaign = db.get(MarketingCampaign, item.campaign_id)
        if parent_campaign is None or parent_campaign.status == "CANCELLED":
            _save_result(
                db, publication_id, status="CANCELLED",
                last_error="Campagne parente annulée avant diffusion.",
            )
            processed += 1
            continue
        try:
            result = await publisher.publish(db, item)
        except TelegramSendError as exc:
            publication_status = "UNCERTAIN" if exc.delivery_uncertain else "FAILED"
            _save_result(
                db, publication_id, status=publication_status,
                last_error=(str(exc) or type(exc).__name__)[:1000],
            )
        except httpx.HTTPStatusError as exc:
            response_status = exc.response.status_code if exc.response is not None else 0
            error_text = (str(exc) or f"Erreur HTTP fournisseur {response_status}")[:1000]
            if response_status == 429 and item.attempt_count < 5:
                retry_after = 60
                if exc.response is not None:
                    try:
                        retry_after = int(exc.response.headers.get("Retry-After", "60"))
                    except (TypeError, ValueError):
                        retry_after = 60
                retry_after = min(max(retry_after, 30), 3600)
                _save_result(
                    db, publication_id, status="SCHEDULED",
                    scheduled_at=now_utc() + timedelta(seconds=retry_after),
                    last_error=f"Limite fournisseur (429) : nouvelle tentative dans {retry_after}s.",
                )
            else:
                publication_status = "FAILED" if 400 <= response_status < 500 else "UNCERTAIN"
                _save_result(
                    db, publication_id, status=publication_status,
                    last_error=error_text,
                )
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




METRICS_SYNC_INTERVAL = timedelta(hours=6)
FACEBOOK_POST_METRICS = (
    "post_media_view",
    "post_total_media_view_unique",
    "post_reactions_by_type_total",
)
INSTAGRAM_FEED_METRICS = (
    "comments",
    "likes",
    "reach",
    "saved",
    "shares",
    "total_interactions",
    "views",
)


def _extract_insight_values(payload: dict) -> dict:
    """Extract only values actually returned by Meta; never turn missing data into zero."""
    extracted = {}
    for metric in payload.get("data") or []:
        name = metric.get("name")
        if not name:
            continue
        values = metric.get("values") or []
        value = values[0].get("value") if values else None
        if value is None and isinstance(metric.get("total_value"), dict):
            value = metric["total_value"].get("value")
        if value is not None:
            extracted[name] = value
    return extracted


async def _sync_one_publication_metrics(db: Session, item: MarketingPublication) -> None:
    attempted_at = now_utc()
    values = {}
    errors = {}

    if item.channel == "FACEBOOK":
        try:
            post = await publisher._meta_request(
                "GET",
                item.provider_publication_id,
                params={
                    "fields": (
                        "shares,comments.limit(0).summary(true),"
                        "reactions.limit(0).summary(true)"
                    )
                },
            )
            shares = post.get("shares") or {}
            comments = (post.get("comments") or {}).get("summary") or {}
            reactions = (post.get("reactions") or {}).get("summary") or {}
            if shares.get("count") is not None:
                values["shares"] = shares["count"]
            if comments.get("total_count") is not None:
                values["comments"] = comments["total_count"]
            if reactions.get("total_count") is not None:
                values["reactions"] = reactions["total_count"]
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors["post_engagement"] = (str(exc) or type(exc).__name__)[:500]

        try:
            insights = await publisher._meta_request(
                "GET",
                f"{item.provider_publication_id}/insights",
                params={"metric": ",".join(FACEBOOK_POST_METRICS)},
            )
            values.update(_extract_insight_values(insights))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors["post_insights"] = (str(exc) or type(exc).__name__)[:500]

    elif item.channel == "INSTAGRAM":
        try:
            insights = await publisher._meta_request(
                "GET",
                f"{item.provider_publication_id}/insights",
                params={"metric": ",".join(INSTAGRAM_FEED_METRICS)},
            )
            values.update(_extract_insight_values(insights))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors["media_insights"] = (str(exc) or type(exc).__name__)[:500]

    metrics = dict(item.metrics or {})
    meta = dict(metrics.get("meta") or {})
    previous_values = dict(meta.get("values") or {})
    previous_values.update(values)
    meta["platform"] = item.channel
    meta["values"] = previous_values
    meta["last_attempt_at"] = attempted_at.isoformat()
    if values:
        meta["last_success_at"] = attempted_at.isoformat()
    requested = (
        FACEBOOK_POST_METRICS + ("shares", "comments", "reactions")
        if item.channel == "FACEBOOK"
        else INSTAGRAM_FEED_METRICS
    )
    meta["not_returned"] = [name for name in requested if name not in values]
    meta["status"] = (
        "FAILED" if errors and not values
        else "PARTIAL" if errors or meta["not_returned"]
        else "SUCCESS"
    )
    meta["errors"] = errors
    metrics["meta"] = meta
    item.metrics = metrics
    item.last_metrics_sync_at = attempted_at
    db.commit()


async def sync_due_metrics(db: Session, limit: int = 10) -> int:
    """Refresh published Facebook/Instagram metrics at a conservative six-hour cadence."""
    cutoff = now_utc() - METRICS_SYNC_INTERVAL
    due = (
        db.query(MarketingPublication)
        .filter(
            MarketingPublication.status == "PUBLISHED",
            MarketingPublication.channel.in_(("FACEBOOK", "INSTAGRAM")),
            MarketingPublication.provider_publication_id.is_not(None),
            or_(
                MarketingPublication.last_metrics_sync_at.is_(None),
                MarketingPublication.last_metrics_sync_at <= cutoff,
            ),
        )
        .order_by(MarketingPublication.last_metrics_sync_at.asc().nullsfirst())
        .limit(limit)
        .all()
    )
    synced = 0
    for item in due:
        await _sync_one_publication_metrics(db, item)
        synced += 1
    return synced


async def ensure_daily_publications(db: Session) -> int:
    """Fan out today's automatically generated campaigns to enabled channels."""
    if not settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED:
        return 0

    from app.models.marketing_campaign import MarketingCampaign
    from app.services.marketing_channel_content import adapt_campaign_copy

    campaigns = (
        db.query(MarketingCampaign)
        .filter(
            MarketingCampaign.title.like("AUTO_TG:%"),
            MarketingCampaign.content.is_not(None),
            MarketingCampaign.scheduled_at.is_not(None),
            MarketingCampaign.scheduled_at >= now_utc() - timedelta(hours=24),
            MarketingCampaign.status != "CANCELLED",
        )
        .order_by(MarketingCampaign.scheduled_at.asc())
        .all()
    )
    created = 0

    for campaign in campaigns:
        # Facebook supports text-only Page feed posts.
        if (
            settings.MARKETING_FACEBOOK_ENABLED
            and settings.META_PAGE_ID
            and settings.META_PAGE_ACCESS_TOKEN
            and is_facebook_daily_slot(campaign.scheduled_at)
        ):
            exists = db.query(MarketingPublication.id).filter_by(
                campaign_id=campaign.id,
                channel="FACEBOOK",
                destination=settings.META_PAGE_ID,
            ).first()
            if not exists:
                try:
                    copy = await adapt_campaign_copy(
                        campaign.content, "FACEBOOK", campaign.language,
                    )
                    db.add(MarketingPublication(
                        campaign_id=campaign.id,
                        channel="FACEBOOK",
                        destination=settings.META_PAGE_ID,
                        content=copy,
                        scheduled_at=campaign.scheduled_at,
                        status="SCHEDULED",
                    ))
                    db.commit()
                    created += 1
                except Exception:
                    db.rollback()
                    logger.exception(
                        "[GANSEKOU MARKETING] Facebook adaptation failed campaign=%s",
                        campaign.id,
                    )

        # Instagram Feed requires a publicly fetchable media asset. Never
        # fabricate a media URL or attempt a text-only feed publication.
        if settings.MARKETING_INSTAGRAM_ENABLED:
            exists = db.query(MarketingPublication.id).filter_by(
                campaign_id=campaign.id,
                channel="INSTAGRAM",
                destination=settings.META_PAGE_ID,
            ).first()
            if not exists and is_public_jpeg_url(campaign.media_url) and settings.META_PAGE_ID and settings.META_PAGE_ACCESS_TOKEN:
                try:
                    copy = await adapt_campaign_copy(
                        campaign.content, "INSTAGRAM", campaign.language,
                    )
                    db.add(MarketingPublication(
                        campaign_id=campaign.id,
                        channel="INSTAGRAM",
                        destination=settings.META_PAGE_ID,
                        content=copy,
                        media_url=campaign.media_url,
                        media_type="IMAGE",
                        scheduled_at=campaign.scheduled_at,
                        status="SCHEDULED",
                    ))
                    db.commit()
                    created += 1
                except Exception:
                    db.rollback()
                    logger.exception(
                        "[GANSEKOU MARKETING] Instagram adaptation failed campaign=%s",
                        campaign.id,
                    )
            elif not exists:
                logger.debug(
                    "[GANSEKOU MARKETING] Instagram skipped campaign=%s: "
                    "no public HTTPS JPEG asset is attached.",
                    campaign.id,
                )

        # WhatsApp outbound marketing is sent only to the latest explicit
        # consent state and only through the configured approved template.
        if (
            settings.MARKETING_WHATSAPP_ENABLED
            and settings.MARKETING_WHATSAPP_TEMPLATE_NAME
            and settings.MARKETING_WHATSAPP_TEMPLATE_BODY_VARIABLE
        ):
            latest = (
                select(
                    MarketingConsent.external_user_id.label("recipient"),
                    MarketingConsent.status.label("status"),
                    func.row_number().over(
                        partition_by=MarketingConsent.external_user_id,
                        order_by=(
                            MarketingConsent.captured_at.desc(),
                            MarketingConsent.id.desc(),
                        ),
                    ).label("row_number"),
                )
                .where(
                    MarketingConsent.channel == "WHATSAPP",
                    MarketingConsent.purpose == "MARKETING",
                )
                .subquery()
            )
            recipients = [
                row[0] for row in db.execute(
                    select(latest.c.recipient).where(
                        latest.c.row_number == 1,
                        latest.c.status == "GRANTED",
                    )
                ).all()
            ]
            if recipients:
                try:
                    copy = await adapt_campaign_copy(
                        campaign.content, "WHATSAPP", campaign.language,
                    )
                    for recipient in recipients:
                        exists = db.query(MarketingPublication.id).filter_by(
                            campaign_id=campaign.id,
                            channel="WHATSAPP",
                            destination=recipient,
                        ).first()
                        if exists:
                            continue
                        db.add(MarketingPublication(
                            campaign_id=campaign.id,
                            channel="WHATSAPP",
                            destination=recipient,
                            content=copy,
                            scheduled_at=campaign.scheduled_at,
                            status="SCHEDULED",
                        ))
                        created += 1
                    db.commit()
                except Exception:
                    db.rollback()
                    logger.exception(
                        "[GANSEKOU MARKETING] WhatsApp adaptation failed campaign=%s",
                        campaign.id,
                    )
    return created


async def run_worker(session_factory, stop_event: asyncio.Event) -> None:
    logger.info("[GANSEKOU MARKETING] Worker multicanal démarré.")
    next_metrics_poll = now_utc()
    while not stop_event.is_set():
        try:
            with session_factory() as db:
                if settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED:
                    from app.services.marketing_daily_scheduler import ensure_daily_campaigns
                    await ensure_daily_campaigns(db)
                    await ensure_daily_publications(db)
                await process_due(db)
                if now_utc() >= next_metrics_poll:
                    await sync_due_metrics(db)
                    next_metrics_poll = now_utc() + timedelta(seconds=METRICS_POLL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[GANSEKOU MARKETING] Erreur worker multicanal.")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            pass
