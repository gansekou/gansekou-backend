from datetime import datetime, timezone
import re
from uuid import UUID
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy import func, select

from app.api.routes.marketing import require_marketing_admin
from app.core.config import settings
from app.core.security import get_current_user
from app.database.session import get_db
from app.models.marketing_campaign import MarketingCampaign, MarketingChannel
from app.models.marketing_publication import MarketingConsent, MarketingPublication
from app.models.user import User
from app.services.marketing_multichannel_service import is_public_jpeg_url, publisher
from app.schemas.marketing_publication import (
    MarketingConsentCreate, MarketingConsentOut, PublicationCreate, PublicationOut,
    PublicationFanoutCreate, PublicationRetry, MarketingConsentSelfUpdate,
)


router = APIRouter()


def _admin(current_user: User = Depends(get_current_user)) -> User:
    require_marketing_admin(current_user)
    return current_user


@router.get("/meta/connection", dependencies=[Depends(_admin)])
async def check_meta_page_connection():
    """Verify the configured Page Access Token without exposing the token."""
    if not settings.META_PAGE_ID or not settings.META_PAGE_ACCESS_TOKEN:
        raise HTTPException(503, "META_PAGE_ID ou META_PAGE_ACCESS_TOKEN manquant dans Railway.")
    try:
        identity = await publisher._meta_request(
            "GET", "me", params={"fields": "id,name"},
        )
    except httpx.HTTPStatusError:
        raise HTTPException(
            502,
            "Meta a refusé le Page Access Token. Vérifiez sa validité et les autorisations de la Page.",
        ) from None
    except httpx.RequestError:
        raise HTTPException(503, "Meta est momentanément inaccessible. Réessayez plus tard.") from None

    returned_page_id = str(identity.get("id") or "")
    if returned_page_id != str(settings.META_PAGE_ID):
        raise HTTPException(
            409,
            "Le jeton Meta est valide, mais il ne correspond pas au META_PAGE_ID configuré.",
        )
    return {
        "status": "connected",
        "page_id": returned_page_id,
        "page_name": identity.get("name"),
        "token_exposed": False,
    }


@router.post(
    "/campaigns/{campaign_id}",
    response_model=PublicationOut,
    status_code=201,
    dependencies=[Depends(_admin)],
)
def create_publication(
    campaign_id: UUID,
    data: PublicationCreate,
    db: Session = Depends(get_db),
):
    if not settings.MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED:
        raise HTTPException(
            503,
            "Le moteur de publication multicanal n'est pas encore activé.",
        )
    campaign = db.get(MarketingCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campagne introuvable.")
    if not {
        "TELEGRAM": settings.MARKETING_TELEGRAM_ENABLED,
        "FACEBOOK": settings.MARKETING_FACEBOOK_ENABLED,
        "INSTAGRAM": settings.MARKETING_INSTAGRAM_ENABLED,
        "WHATSAPP": settings.MARKETING_WHATSAPP_ENABLED,
    }[data.channel]:
        raise HTTPException(409, f"Le canal {data.channel} est désactivé.")
    if data.scheduled_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "La date de publication doit être future.")
    if data.channel == "TELEGRAM" and len(data.content.encode("utf-16-le")) // 2 > 4096:
        raise HTTPException(422, "Le texte Telegram dépasse 4096 unités UTF-16.")
    if data.channel == "INSTAGRAM" and len(data.content) > 2200:
        raise HTTPException(422, "La légende Instagram dépasse 2200 caractères.")
    if data.channel == "WHATSAPP" and len(data.content) > 1024:
        raise HTTPException(422, "Le texte WhatsApp dépasse 1024 caractères.")
    if data.channel == "TELEGRAM":
        raise HTTPException(
            409,
            "Telegram reste géré par le moteur de campagnes existant afin d’éviter les doubles publications.",
        )
    elif data.channel in {"FACEBOOK", "INSTAGRAM"}:
        if not settings.META_PAGE_ID or not settings.META_PAGE_ACCESS_TOKEN:
            raise HTTPException(503, "La Page Meta et son jeton ne sont pas configurés.")
        destination = settings.META_PAGE_ID
    else:
        destination = data.destination
    media_url = data.media_url or campaign.media_url
    if data.channel == "INSTAGRAM":
        if not is_public_jpeg_url(media_url):
            raise HTTPException(
                422, "Instagram exige une URL HTTPS publique pour le média."
            )
    if data.channel == "WHATSAPP":
        if not data.destination or not re.fullmatch(r"[1-9][0-9]{7,14}", data.destination):
            raise HTTPException(422, "Le destinataire WhatsApp doit être au format international E.164, sans + ni espaces.")
        if not settings.MARKETING_WHATSAPP_TEMPLATE_NAME or not settings.MARKETING_WHATSAPP_TEMPLATE_BODY_VARIABLE:
            raise HTTPException(
                503, "Aucun modèle WhatsApp approuvé n'est configuré."
            )

    publication = MarketingPublication(
        campaign_id=campaign.id,
        channel=data.channel,
        destination=destination,
        content=data.content,
        media_url=media_url if data.channel == "INSTAGRAM" else None,
        media_type=(data.media_type or "IMAGE") if data.channel == "INSTAGRAM" else None,
        scheduled_at=data.scheduled_at,
        status="SCHEDULED",
    )
    db.add(publication)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409, "Une publication existe déjà pour cette campagne et ce réseau."
        ) from None
    db.refresh(publication)
    return publication


@router.get(
    "/campaigns/{campaign_id}",
    response_model=list[PublicationOut],
    dependencies=[Depends(_admin)],
)
def list_campaign_publications(
    campaign_id: UUID,
    db: Session = Depends(get_db),
):
    if db.get(MarketingCampaign, campaign_id) is None:
        raise HTTPException(404, "Campagne introuvable.")
    return (
        db.query(MarketingPublication)
        .filter(MarketingPublication.campaign_id == campaign_id)
        .order_by(MarketingPublication.scheduled_at.asc())
        .all()
    )


@router.get("/status", dependencies=[Depends(_admin)])
def publication_status(db: Session = Depends(get_db)):
    from sqlalchemy import func

    counts = dict(
        db.query(MarketingPublication.status, func.count())
        .group_by(MarketingPublication.status)
        .all()
    )
    return {
        "automatic_publication_enabled": settings.MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED,
        "daily_autopublish_enabled": settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED,
        "meta_page_configured": bool(settings.META_PAGE_ID and settings.META_PAGE_ACCESS_TOKEN),
        "whatsapp_marketing_template_configured": bool(
            settings.MARKETING_WHATSAPP_TEMPLATE_NAME
            and settings.MARKETING_WHATSAPP_TEMPLATE_BODY_VARIABLE
        ),
        "instagram_media_requirement": "PUBLIC_HTTPS_JPEG",
        "meta_metrics_sync": {"enabled": settings.MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED, "interval_hours": 6, "channels": ["FACEBOOK", "INSTAGRAM"]},
        "instagram_default_image_configured": is_public_jpeg_url(settings.MARKETING_INSTAGRAM_DEFAULT_IMAGE_URL),
        "required_permissions": {
            "FACEBOOK": ["pages_manage_posts", "pages_read_engagement", "pages_show_list", "read_insights", "Page task ANALYZE"],
            "INSTAGRAM": ["instagram_basic", "instagram_content_publish", "instagram_manage_insights", "pages_read_engagement"],
            "WHATSAPP": ["whatsapp_business_messaging"],
        },
        "channels": {
            "TELEGRAM": settings.MARKETING_TELEGRAM_ENABLED,
            "FACEBOOK": settings.MARKETING_FACEBOOK_ENABLED,
            "INSTAGRAM": settings.MARKETING_INSTAGRAM_ENABLED,
            "WHATSAPP": settings.MARKETING_WHATSAPP_ENABLED,
        },
        "counts": counts,
    }



@router.post(
    "/consents",
    response_model=MarketingConsentOut,
    status_code=201,
    dependencies=[Depends(_admin)],
)
def record_marketing_consent(
    data: MarketingConsentCreate,
    db: Session = Depends(get_db),
):
    """Store auditable evidence of an explicit WhatsApp marketing opt-in/out."""
    if not data.evidence:
        raise HTTPException(422, "La preuve du consentement est obligatoire.")
    recipient = re.sub(r"\D", "", data.external_user_id)
    if not re.fullmatch(r"[1-9][0-9]{7,14}", recipient):
        raise HTTPException(422, "Le numéro WhatsApp doit être au format international E.164.")
    if data.idempotency_key:
        existing = db.query(MarketingConsent).filter_by(
            idempotency_key=data.idempotency_key,
        ).first()
        if existing:
            if (
                existing.external_user_id != recipient
                or existing.status != data.status
                or existing.source != data.source
            ):
                raise HTTPException(409, "Clé d’idempotence déjà utilisée pour un autre événement.")
            return existing

    consent = MarketingConsent(
        channel="WHATSAPP",
        external_user_id=recipient,
        purpose="MARKETING",
        status=data.status,
        source=data.source,
        idempotency_key=data.idempotency_key,
        evidence=data.evidence,
    )
    db.add(consent)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Cet événement de consentement existe déjà.") from None
    db.refresh(consent)
    return consent


@router.get(
    "/consents",
    response_model=list[MarketingConsentOut],
    dependencies=[Depends(_admin)],
)
def list_marketing_consents(
    recipient: str | None = Query(default=None, max_length=191),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    query = db.query(MarketingConsent).filter(
        MarketingConsent.channel == "WHATSAPP",
        MarketingConsent.purpose == "MARKETING",
    )
    if recipient:
        query = query.filter(MarketingConsent.external_user_id == recipient)
    return query.order_by(
        MarketingConsent.captured_at.desc()
    ).limit(limit).all()



@router.post(
    "/campaigns/{campaign_id}/fanout",
    response_model=list[PublicationOut],
    status_code=201,
    dependencies=[Depends(_admin)],
)
async def adapt_and_schedule_campaign(
    campaign_id: UUID,
    data: PublicationFanoutCreate,
    db: Session = Depends(get_db),
):
    """Generate a distinct copy per enabled network and schedule each delivery."""
    from app.services.marketing_channel_content import adapt_campaign_copy

    if not settings.MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED:
        raise HTTPException(503, "Le moteur multicanal n'est pas activé.")
    campaign = db.get(MarketingCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campagne introuvable.")
    if not campaign.content or not campaign.content.strip():
        raise HTTPException(409, "La campagne ne contient aucun texte source.")
    if data.scheduled_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "La date de publication doit être future.")
    instagram_media_url = data.media_url or campaign.media_url
    if "INSTAGRAM" in data.channels and settings.MARKETING_INSTAGRAM_ENABLED and not is_public_jpeg_url(instagram_media_url):
        raise HTTPException(422, "Instagram exige un média public accessible en HTTPS.")

    channel_flags = {
        "TELEGRAM": settings.MARKETING_TELEGRAM_ENABLED,
        "FACEBOOK": settings.MARKETING_FACEBOOK_ENABLED,
        "INSTAGRAM": settings.MARKETING_INSTAGRAM_ENABLED,
        "WHATSAPP": settings.MARKETING_WHATSAPP_ENABLED,
    }
    created = []
    skipped = []

    for channel in dict.fromkeys(data.channels):
        if not channel_flags[channel]:
            skipped.append(f"{channel}: désactivé")
            continue

        if channel == "WHATSAPP":
            if not settings.MARKETING_WHATSAPP_TEMPLATE_NAME or not settings.MARKETING_WHATSAPP_TEMPLATE_BODY_VARIABLE:
                skipped.append("WHATSAPP: modèle approuvé avec variable {{1}} non configuré")
                continue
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
            if not recipients:
                skipped.append("WHATSAPP: aucun consentement marketing actif")
                continue
            destination_values = recipients
        elif channel == "TELEGRAM":
            skipped.append("TELEGRAM: géré par le moteur historique pour éviter les doublons")
            continue
        elif channel == "FACEBOOK":
            if not settings.META_PAGE_ID or not settings.META_PAGE_ACCESS_TOKEN:
                skipped.append("FACEBOOK: Page ou jeton Meta absent")
                continue
            destination_values = [settings.META_PAGE_ID]
        else:
            if not settings.META_PAGE_ID or not settings.META_PAGE_ACCESS_TOKEN:
                skipped.append("INSTAGRAM: Page ou jeton Meta absent")
                continue
            destination_values = [settings.META_PAGE_ID]

        try:
            adapted = await adapt_campaign_copy(
                campaign.content, channel, campaign.language,
            )
        except Exception as exc:
            skipped.append(f"{channel}: adaptation impossible ({type(exc).__name__})")
            continue

        for destination in destination_values:
            exists = db.query(MarketingPublication.id).filter_by(
                campaign_id=campaign.id,
                channel=channel,
                destination=destination,
            ).first()
            if exists:
                continue
            publication = MarketingPublication(
                campaign_id=campaign.id,
                channel=channel,
                destination=destination,
                content=adapted,
                media_url=instagram_media_url if channel == "INSTAGRAM" else None,
                media_type=(data.media_type or "IMAGE") if channel == "INSTAGRAM" else None,
                scheduled_at=data.scheduled_at,
                status="SCHEDULED",
            )
            db.add(publication)
            created.append(publication)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Conflit : une publication existe déjà.") from None

    for item in created:
        db.refresh(item)
    # Expose les canaux ignorés dans les logs serveur ; les publications
    # créées restent la réponse contractuelle de cet endpoint.
    if skipped:
        import logging
        logging.getLogger("uvicorn.error").warning(
            "[GANSEKOU MARKETING] Fanout partiel campagne=%s : %s",
            campaign_id, "; ".join(skipped),
        )
    return created



@router.post(
    "/{publication_id}/retry",
    response_model=PublicationOut,
    dependencies=[Depends(_admin)],
)
def retry_publication(
    publication_id: UUID,
    data: PublicationRetry,
    db: Session = Depends(get_db),
):
    publication = (
        db.query(MarketingPublication)
        .filter(MarketingPublication.id == publication_id)
        .with_for_update()
        .first()
    )
    if publication is None:
        raise HTTPException(404, "Publication introuvable.")
    if publication.status not in {"FAILED", "UNCERTAIN"}:
        raise HTTPException(409, f"Relance impossible : statut {publication.status}.")
    if publication.status == "UNCERTAIN" and not data.confirmed_not_published:
        raise HTTPException(
            409,
            "Résultat incertain : vérifiez d'abord le réseau et confirmez "
            "confirmed_not_published=true avant toute relance.",
        )
    if publication.attempt_count >= 5:
        raise HTTPException(409, "Nombre maximal de tentatives atteint.")
    scheduled_at = data.scheduled_at or datetime.now(timezone.utc)
    if scheduled_at <= datetime.now(timezone.utc):
        scheduled_at = datetime.now(timezone.utc)
    publication.status = "SCHEDULED"
    publication.scheduled_at = scheduled_at
    publication.claimed_at = None
    publication.last_error = None
    publication.provider_publication_id = None
    publication.provider_response = None
    publication.metrics = None
    db.commit()
    db.refresh(publication)
    return publication



@router.post(
    "/consents/me",
    response_model=MarketingConsentOut,
    status_code=201,
)
def update_my_whatsapp_marketing_consent(
    data: MarketingConsentSelfUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Capture opt-in/out against the authenticated account's own phone."""
    phone = re.sub(r"\D", "", current_user.phone or "")
    if not re.fullmatch(r"[1-9][0-9]{7,14}", phone):
        raise HTTPException(
            409,
            "Ajoutez d'abord un numéro WhatsApp valide à votre profil GANSEKOU.",
        )
    consent = MarketingConsent(
        channel="WHATSAPP",
        external_user_id=phone,
        purpose="MARKETING",
        status=data.status,
        source="USER_ACCOUNT",
        evidence={
            "capture": "authenticated_user_preference",
            "user_id": str(current_user.id),
            "consent_text_version": data.consent_text_version,
            "checked": data.status == "GRANTED",
        },
    )
    db.add(consent)
    db.commit()
    db.refresh(consent)
    return consent
