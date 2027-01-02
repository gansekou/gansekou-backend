from datetime import datetime, timedelta
from uuid import UUID
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.routes.marketing import require_marketing_admin
from app.core.config import settings
from app.core.security import get_current_user
from app.database.session import get_db
from app.models.marketing_campaign import MarketingCampaign, MarketingChannel
from app.models.user import User
from app.schemas.marketing_campaign import (
    CampaignConfirmPublished,
    CampaignCreate,
    CampaignGenerate,
    CampaignOut,
    CampaignRetry,
    CampaignSchedule,
    CampaignUpdate,
)
from app.services import marketing_campaign_content as content_generator
from app.services import marketing_campaign_service as engine
from app.services.telegram_marketing_service import TelegramSendError


def marketing_admin(current_user: User = Depends(get_current_user)) -> User:
    require_marketing_admin(current_user)
    return current_user


router = APIRouter(dependencies=[Depends(marketing_admin)])

EDITABLE = ("DRAFT", "SCHEDULED", "FAILED")
# Tolérance pour « publier maintenant » malgré le décalage d'horloge.
PAST_TOLERANCE = timedelta(minutes=5)
REPOST_DELAY = timedelta(hours=24)


def _get(db: Session, campaign_id: UUID, lock: bool = False) -> MarketingCampaign:
    query = db.query(MarketingCampaign).filter(
        MarketingCampaign.id == campaign_id
    )

    if lock:
        query = query.with_for_update()

    campaign = query.first()

    if campaign is None:
        raise HTTPException(404, "Campagne introuvable.")

    return campaign


def _require_status(campaign: MarketingCampaign, *allowed: str) -> None:
    if campaign.status not in allowed:
        raise HTTPException(
            409,
            f"Action impossible : la campagne est {campaign.status}.",
        )


def _valid_media_url(value: str | None) -> bool:
    if value is None:
        return True
    parsed = urlparse(value)
    return parsed.scheme == "https" and parsed.path.lower().endswith((".jpg", ".jpeg"))


def _set_content(campaign: MarketingCampaign, content: str) -> None:
    if engine.content_length(content) > engine.MAX_CONTENT_LENGTH:
        raise HTTPException(422, "Contenu trop long pour Telegram (4096).")

    campaign.content = content
    campaign.content_hash = engine.content_hash(content)


def _schedule(
    db: Session,
    campaign: MarketingCampaign,
    scheduled_at: datetime,
) -> None:
    if not campaign.content:
        raise HTTPException(409, "Ajoutez ou générez un contenu avant.")

    if scheduled_at < engine.now_utc() - PAST_TOLERANCE:
        raise HTTPException(422, "La date de programmation est passée.")

    already_sent = (
        db.query(MarketingCampaign.id)
        .filter(
            MarketingCampaign.id != campaign.id,
            MarketingCampaign.destination == campaign.destination,
            MarketingCampaign.content_hash == campaign.content_hash,
            MarketingCampaign.status == "SENT",
            MarketingCampaign.sent_at > scheduled_at - REPOST_DELAY,
        )
        .first()
    )

    if already_sent:
        raise HTTPException(
            409, "Ce contenu a déjà été publié dans les dernières 24 h."
        )

    campaign.status = "SCHEDULED"
    campaign.scheduled_at = scheduled_at
    campaign.last_error = None


def _save(db: Session, campaign: MarketingCampaign) -> MarketingCampaign:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "Une campagne au contenu identique est déjà programmée, "
            "en cours d'envoi ou à vérifier.",
        ) from None

    db.refresh(campaign)

    return campaign


# ============================================================
# MOTEUR ET CANAL
# ============================================================

@router.get("/engine/status")
def engine_status(db: Session = Depends(get_db)):
    counts = dict(
        db.query(MarketingCampaign.status, func.count())
        .group_by(MarketingCampaign.status)
        .all()
    )
    channel = db.get(MarketingChannel, engine.allowed_destination())
    next_due = (
        db.query(func.min(MarketingCampaign.scheduled_at))
        .filter(MarketingCampaign.status == "SCHEDULED")
        .scalar()
    )

    return {
        "mode": "AUTOMATIC",
        "enabled": settings.MARKETING_TELEGRAM_ENABLED,
        "telegram_configured": bool(settings.TELEGRAM_BOT_TOKEN),
        # État du worker de l'instance qui répond.
        "worker": engine.worker_state,
        "destination": engine.allowed_destination(),
        "destination_chat_id": channel.chat_id if channel else None,
        "channel_verified_at": channel.verified_at if channel else None,
        "campaigns_by_status": counts,
        "next_scheduled_at": next_due,
        "daily_autopublish_enabled": (
            settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED
        ),
    }


@router.post("/channel/verify")
async def verify_channel(db: Session = Depends(get_db)):
    try:
        return await engine.verify_channel(db)
    except (engine.ChannelError, TelegramSendError) as exc:
        raise HTTPException(502, str(exc)) from None


@router.post("/channel/test")
async def test_channel(db: Session = Depends(get_db)):
    """Publie un message visible par les abonnés du canal."""

    try:
        return await engine.send_test_message(db)
    except (engine.ChannelError, TelegramSendError) as exc:
        raise HTTPException(502, str(exc)) from None


# ============================================================
# CAMPAGNES
# ============================================================

@router.post("", response_model=CampaignOut, status_code=status.HTTP_201_CREATED)
def create_campaign(
    data: CampaignCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    destination = engine.allowed_destination()

    if data.destination and data.destination.lower() != destination:
        raise HTTPException(403, "Destination Telegram non autorisée.")

    campaign = MarketingCampaign(
        title=data.title,
        language=data.language,
        destination=destination,
        status="DRAFT",
        created_by_id=current_user.id,
    )

    if data.content:
        _set_content(campaign, data.content)
    if data.media_url is not None:
        if not _valid_media_url(data.media_url):
            raise HTTPException(422, "Le média Instagram doit être une image JPEG publique en HTTPS.")
        campaign.media_url = data.media_url

    if data.scheduled_at:
        _schedule(db, campaign, data.scheduled_at)

    db.add(campaign)

    return _save(db, campaign)


@router.get("", response_model=list[CampaignOut])
def list_campaigns(
    campaign_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = db.query(MarketingCampaign)

    if campaign_status:
        query = query.filter(
            MarketingCampaign.status == campaign_status.upper()
        )

    return (
        query.order_by(MarketingCampaign.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.get("/{campaign_id}", response_model=CampaignOut)
def get_campaign(campaign_id: UUID, db: Session = Depends(get_db)):
    return _get(db, campaign_id)


@router.patch("/{campaign_id}", response_model=CampaignOut)
def update_campaign(
    campaign_id: UUID,
    data: CampaignUpdate,
    db: Session = Depends(get_db),
):
    campaign = _get(db, campaign_id, lock=True)
    _require_status(campaign, *EDITABLE)

    if data.title:
        campaign.title = data.title

    if data.language:
        campaign.language = data.language

    if "content" in data.model_fields_set:
        if data.content is not None:
            _set_content(campaign, data.content)
        campaign.media_url = data.media_url if _valid_media_url(data.media_url) else None
        if data.media_url is not None and not _valid_media_url(data.media_url):
            raise HTTPException(422, "Le média Instagram doit être une image JPEG publique en HTTPS.")
    elif "media_url" in data.model_fields_set:
        if not _valid_media_url(data.media_url):
            raise HTTPException(422, "Le média Instagram doit être une image JPEG publique en HTTPS.")
        campaign.media_url = data.media_url

    return _save(db, campaign)


@router.post("/{campaign_id}/generate", response_model=CampaignOut)
async def generate_campaign_content(
    campaign_id: UUID,
    data: CampaignGenerate,
    db: Session = Depends(get_db),
):
    campaign = _get(db, campaign_id)
    # Un brouillon seulement : un texte programmé ne change pas sans relecture.
    _require_status(campaign, "DRAFT", "FAILED")

    text, media_url = await content_generator.generate_with_media(
        db,
        focus=data.focus,
        language=campaign.language,
        content_id=data.content_id,
        instructions=data.instructions,
        prefer_media=True,
    )

    campaign = _get(db, campaign_id, lock=True)
    _require_status(campaign, "DRAFT", "FAILED")
    _set_content(campaign, text)
    campaign.media_url = media_url

    return _save(db, campaign)


@router.post("/{campaign_id}/schedule", response_model=CampaignOut)
def schedule_campaign(
    campaign_id: UUID,
    data: CampaignSchedule,
    db: Session = Depends(get_db),
):
    campaign = _get(db, campaign_id, lock=True)
    _require_status(campaign, "DRAFT", "SCHEDULED")
    _schedule(db, campaign, data.scheduled_at)

    return _save(db, campaign)


@router.post("/{campaign_id}/cancel", response_model=CampaignOut)
def cancel_campaign(campaign_id: UUID, db: Session = Depends(get_db)):
    campaign = _get(db, campaign_id, lock=True)
    _require_status(campaign, *EDITABLE)
    campaign.status = "CANCELLED"

    return _save(db, campaign)


@router.post("/{campaign_id}/retry", response_model=CampaignOut)
def retry_campaign(
    campaign_id: UUID,
    data: CampaignRetry,
    db: Session = Depends(get_db),
):
    campaign = _get(db, campaign_id, lock=True)
    _require_status(campaign, "FAILED", "UNCERTAIN")

    if campaign.status == "UNCERTAIN" and not data.confirmed_not_published:
        raise HTTPException(
            409,
            "Vérifiez d'abord le canal : envoyez "
            "confirmed_not_published=true si le message n'y est pas.",
        )

    if campaign.attempt_count >= engine.MAX_ATTEMPTS:
        raise HTTPException(409, "Nombre maximal de tentatives atteint.")

    _schedule(db, campaign, data.scheduled_at or engine.now_utc())

    return _save(db, campaign)


@router.post("/{campaign_id}/confirm-published", response_model=CampaignOut)
def confirm_published(
    campaign_id: UUID,
    data: CampaignConfirmPublished,
    db: Session = Depends(get_db),
):
    """Clôt une campagne UNCERTAIN dont le message est bien sur le canal."""

    campaign = _get(db, campaign_id, lock=True)
    _require_status(campaign, "UNCERTAIN")
    campaign.status = "SENT"
    campaign.telegram_message_id = data.telegram_message_id
    campaign.sent_at = campaign.claimed_at
    campaign.last_error = None

    return _save(db, campaign)
