import hmac

from datetime import datetime, timezone
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import get_current_user

from app.database.session import get_db

from app.models.marketing_lead import (
    MarketingAction,
    MarketingLead,
    MarketingTelegramUpdate,
)

from app.models.user import User

from app.schemas.marketing import (
    MarketingActionCreate,
    MarketingActionOut,
    MarketingLeadOut,
)

from app.services.telegram_marketing_service import (
    telegram_marketing_service,
)


router = APIRouter()

ADMIN_ROLES = {
    "ADMIN",
    "ADMINISTRATEUR",
    "PROMOTEUR",
}


def require_marketing_admin(current_user: User):

    if current_user.role not in ADMIN_ROLES:

        raise HTTPException(
            status_code=403,
            detail="Accès réservé à l'administration.",
        )


# ============================================================
# STATUS
# ============================================================

@router.get("/status")
def marketing_status(
    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    return {
        "module": "GANSEKOU AI MARKETING",

        "telegram_configured":
            telegram_marketing_service.is_configured(),

        "webhook_secret_configured":
            bool(settings.TELEGRAM_WEBHOOK_SECRET),

        "enabled":
            settings.MARKETING_TELEGRAM_ENABLED,

        "approval_mode": "HYBRID",
    }


# ============================================================
# REGISTER TELEGRAM WEBHOOK
# ============================================================

@router.post("/telegram/register-webhook")
async def register_telegram_webhook(
    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    if not settings.TELEGRAM_WEBHOOK_SECRET:

        raise HTTPException(
            status_code=503,
            detail="Configure TELEGRAM_WEBHOOK_SECRET.",
        )

    webhook_url = (
        f"{settings.BACKEND_URL.rstrip('/')}"
        "/api/v1/marketing/telegram/webhook"
    )

    await telegram_marketing_service.register_webhook(
        webhook_url,
        settings.TELEGRAM_WEBHOOK_SECRET,
    )

    return {
        "ok": True,
        "webhook_url": webhook_url,
    }


# ============================================================
# TELEGRAM WEBHOOK
# ============================================================

@router.post(
    "/telegram/webhook",
    include_in_schema=False,
)
async def telegram_webhook(
    request: Request,

    x_telegram_bot_api_secret_token: str | None = Header(
        default=None
    ),

    db: Session = Depends(get_db),
):

    expected_secret = settings.TELEGRAM_WEBHOOK_SECRET

    if not expected_secret:

        raise HTTPException(
            status_code=503,
            detail="Webhook Telegram non configuré.",
        )

    if (
        not x_telegram_bot_api_secret_token
        or not hmac.compare_digest(
            x_telegram_bot_api_secret_token,
            expected_secret,
        )
    ):

        raise HTTPException(
            status_code=403,
            detail="Secret webhook invalide.",
        )

    if not settings.MARKETING_TELEGRAM_ENABLED:

        return {
            "ok": True,
            "ignored": "marketing_disabled",
        }

    payload = await request.json()

    update_id = payload.get("update_id")

    if not isinstance(update_id, int):

        raise HTTPException(
            status_code=400,
            detail="update_id Telegram manquant.",
        )

    # Protection contre les événements répétés.

    existing = (
        db.query(MarketingTelegramUpdate)
        .filter_by(telegram_update_id=update_id)
        .first()
    )

    if existing:

        return {
            "ok": True,
            "duplicate": True,
        }

    message = (
        payload.get("message")
        or payload.get("edited_message")
        or {}
    )

    chat = message.get("chat") or {}
    sender = message.get("from") or {}

    chat_id = chat.get("id")
    telegram_user_id = sender.get("id")

    text = message.get("text")

    if not isinstance(chat_id, int):

        return {
            "ok": True,
            "ignored": "unsupported_update",
        }

    # ========================================================
    # IDENTIFICATION DU PROSPECT
    # ========================================================

    lead = None

    if isinstance(telegram_user_id, int):

        lead = (
            db.query(MarketingLead)
            .filter_by(
                telegram_user_id=telegram_user_id
            )
            .first()
        )

        if lead is None:

            lead = MarketingLead(
                telegram_user_id=telegram_user_id,
                telegram_chat_id=chat_id,
                username=sender.get("username"),
                first_name=sender.get("first_name"),
                last_name=sender.get("last_name"),
                language_code=sender.get("language_code"),
            )

            db.add(lead)

        else:

            lead.telegram_chat_id = chat_id

            lead.username = (
                sender.get("username")
                or lead.username
            )

            lead.first_name = (
                sender.get("first_name")
                or lead.first_name
            )

            lead.last_name = (
                sender.get("last_name")
                or lead.last_name
            )

            lead.language_code = (
                sender.get("language_code")
                or lead.language_code
            )

        lead.last_message_at = datetime.now(timezone.utc)

    # ========================================================
    # ENREGISTREMENT DE L'ÉVÉNEMENT
    # ========================================================

    update = MarketingTelegramUpdate(
        telegram_update_id=update_id,
        telegram_message_id=message.get("message_id"),
        chat_id=chat_id,

        telegram_user_id=(
            telegram_user_id
            if isinstance(telegram_user_id, int)
            else None
        ),

        lead=lead,

        message_text=(
            text
            if isinstance(text, str)
            else None
        ),

        update_type=(
            "MESSAGE"
            if message
            else "UNSUPPORTED"
        ),

        payload=payload,
    )

    db.add(update)

    try:

        db.commit()

    except IntegrityError:

        db.rollback()

        return {
            "ok": True,
            "duplicate": True,
        }

    # ========================================================
    # ACCUSÉ DE RÉCEPTION INITIAL
    # ========================================================

    if isinstance(text, str) and text.strip():

        if text.strip().startswith("/start"):

            reply = (
                "Bienvenue chez GANSEKOU ! 🎓\n\n"
                "Nous vous aidons à découvrir nos livres "
                "et ressources éducatives. "
                "Un conseiller pourra vous orienter très bientôt."
            )

        else:

            reply = (
                "Merci pour votre message. "
                "Votre demande a bien été reçue par GANSEKOU. "
                "Notre équipe pourra vous répondre."
            )

        try:

            await telegram_marketing_service.send_message(
                chat_id,
                reply,
            )

        except HTTPException:

            # L'événement est déjà enregistré.
            # Ne pas provoquer un nouveau traitement en boucle.
            pass

    return {
        "ok": True,
        "received": True,
    }


# ============================================================
# LISTE DES PROSPECTS
# ============================================================

@router.get(
    "/leads",
    response_model=list[MarketingLeadOut],
)
def list_marketing_leads(
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
    ),

    db: Session = Depends(get_db),

    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    return (
        db.query(MarketingLead)
        .order_by(MarketingLead.created_at.desc())
        .limit(limit)
        .all()
    )


# ============================================================
# CREATION D'UNE ACTION
# ============================================================

@router.post(
    "/actions",
    response_model=MarketingActionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_marketing_action(
    data: MarketingActionCreate,

    db: Session = Depends(get_db),

    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    action = MarketingAction(
        channel=data.channel,
        action_type=data.action_type,
        title=data.title,
        message_text=data.message_text,
        target_chat_id=data.target_chat_id,
        status="PENDING_APPROVAL",
        created_by_id=current_user.id,
    )

    db.add(action)

    db.commit()

    db.refresh(action)

    return action


# ============================================================
# LISTE DES ACTIONS
# ============================================================

@router.get(
    "/actions",
    response_model=list[MarketingActionOut],
)
def list_marketing_actions(
    action_status: str | None = Query(
        default=None,
        alias="status",
    ),

    limit: int = Query(
        default=50,
        ge=1,
        le=200,
    ),

    db: Session = Depends(get_db),

    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    query = db.query(MarketingAction)

    if action_status:

        query = query.filter(
            MarketingAction.status == action_status.upper()
        )

    return (
        query.order_by(
            MarketingAction.created_at.desc()
        )
        .limit(limit)
        .all()
    )


# ============================================================
# APPROBATION ET PUBLICATION TELEGRAM
# ============================================================

@router.post(
    "/actions/{action_id}/approve",
    response_model=MarketingActionOut,
)
async def approve_marketing_action(
    action_id: UUID,

    db: Session = Depends(get_db),

    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    action = (
        db.query(MarketingAction)
        .filter(MarketingAction.id == action_id)
        .with_for_update()
        .first()
    )

    if action is None:

        raise HTTPException(
            status_code=404,
            detail="Action marketing introuvable.",
        )

    if action.status != "PENDING_APPROVAL":

        raise HTTPException(
            status_code=409,
            detail="Cette action n'est plus en attente de validation.",
        )

    if action.channel != "TELEGRAM":

        raise HTTPException(
            status_code=400,
            detail="Canal non pris en charge dans cette phase.",
        )

    if action.target_chat_id is None:

        raise HTTPException(
            status_code=400,
            detail="target_chat_id est obligatoire pour Telegram.",
        )

    action.status = "APPROVED"

    action.approved_by_id = current_user.id

    action.approved_at = datetime.now(timezone.utc)

    db.commit()

    try:

        message_id = await telegram_marketing_service.send_message(
            action.target_chat_id,
            action.message_text,
        )

        action.status = "SENT"

        action.provider_message_id = message_id

        action.sent_at = datetime.now(timezone.utc)

        action.error_message = None

    except HTTPException as exc:

        action.status = "FAILED"

        action.error_message = str(exc.detail)

    db.commit()

    db.refresh(action)

    return action


# ============================================================
# REFUS D'UNE ACTION
# ============================================================

@router.post(
    "/actions/{action_id}/reject",
    response_model=MarketingActionOut,
)
def reject_marketing_action(
    action_id: UUID,

    db: Session = Depends(get_db),

    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    action = (
        db.query(MarketingAction)
        .filter(MarketingAction.id == action_id)
        .first()
    )

    if action is None:

        raise HTTPException(
            status_code=404,
            detail="Action marketing introuvable.",
        )

    if action.status != "PENDING_APPROVAL":

        raise HTTPException(
            status_code=409,
            detail="Cette action n'est plus en attente de validation.",
        )

    action.status = "REJECTED"

    action.approved_by_id = current_user.id

    action.approved_at = datetime.now(timezone.utc)

    db.commit()

    db.refresh(action)

    return action
