from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.routes.marketing import require_marketing_admin
from app.core.config import settings
from app.core.security import get_current_user
from app.database.session import get_db
from app.models.marketing_campaign import MarketingCampaign
from app.models.marketing_publication import MarketingPublication
from app.models.user import User
from app.schemas.marketing_publication import PublicationCreate, PublicationOut


router = APIRouter()


def _admin(current_user: User = Depends(get_current_user)) -> User:
    require_marketing_admin(current_user)
    return current_user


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
    if data.scheduled_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "La date de publication doit être future.")
    if data.channel == "INSTAGRAM":
        if not data.media_url or not data.media_url.startswith("https://"):
            raise HTTPException(
                422, "Instagram exige une URL HTTPS publique pour le média."
            )
    if data.channel == "WHATSAPP":
        if not data.destination:
            raise HTTPException(422, "Le destinataire WhatsApp est obligatoire.")
        if not settings.MARKETING_WHATSAPP_TEMPLATE_NAME:
            raise HTTPException(
                503, "Aucun modèle WhatsApp approuvé n'est configuré."
            )

    publication = MarketingPublication(
        campaign_id=campaign.id,
        channel=data.channel,
        destination=data.destination,
        content=data.content,
        media_url=data.media_url,
        media_type=data.media_type,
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
        "channels": {
            "TELEGRAM": settings.MARKETING_TELEGRAM_ENABLED,
            "FACEBOOK": settings.MARKETING_FACEBOOK_ENABLED,
            "INSTAGRAM": settings.MARKETING_INSTAGRAM_ENABLED,
            "WHATSAPP": settings.MARKETING_WHATSAPP_ENABLED,
        },
        "counts": counts,
    }
