from uuid import UUID
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload, selectinload

from app.database.session import get_db
from app.core.security import get_current_user
from app.core.premium import user_has_active_subscription, require_premium_access
from app.core.content_access import (
    normalize_content_type,
    require_content_allowed_for_user,
    require_book_purchase_access,
)
from app.models.content import Content
from app.models.ai_usage_log import AIUsageLog
from app.services.contextual_ai_service import (
    get_content_context,
    ask_ai_about_content,
)


router = APIRouter()

CAMEROON_TZ = ZoneInfo("Africa/Douala")


class ContentAIRequest(BaseModel):
    content_id: str
    question: str = Field(min_length=3, max_length=2000)
    language: str = Field(default="FR", pattern="^(FR|EN|fr|en)$")


def get_server_date() -> date:
    return datetime.now(CAMEROON_TZ).date()


def get_quota(db: Session, current_user):
    is_premium = user_has_active_subscription(
        db,
        current_user.id,
    )

    daily_limit = 50 if is_premium else 3

    usage = (
        db.query(AIUsageLog)
        .filter(
            AIUsageLog.user_id == current_user.id,
            AIUsageLog.usage_date == get_server_date(),
        )
        .first()
    )

    used = usage.request_count if usage else 0

    return {
        "is_premium": is_premium,
        "daily_limit": daily_limit,
        "used": used,
        "remaining": max(0, daily_limit - used),
        "usage_date": get_server_date().isoformat(),
    }


@router.get("/content-chat/quota")
def get_content_ai_quota(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return get_quota(db, current_user)


def get_accessible_content(
    db: Session,
    current_user,
    content_id: str,
):
    try:
        parsed_id = UUID(content_id)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="Identifiant de contenu invalide.",
        )

    content = (
        db.query(Content)
        .options(
            joinedload(Content.subject),
            selectinload(Content.levels),
            selectinload(Content.translations),
        )
        .filter(Content.id == parsed_id)
        .first()
    )

    if not content:
        raise HTTPException(
            status_code=404,
            detail="Contenu introuvable.",
        )

    if (
        current_user.role == "ELEVE"
        and content.status != "APPROVED"
    ):
        raise HTTPException(
            status_code=403,
            detail="Ce contenu n'est pas encore disponible pour les élèves.",
        )

    if (content.content_format or "").upper() not in {"TEXT", "PDF"}:
        raise HTTPException(
            status_code=400,
            detail="Kouma IA est uniquement disponible pour les contenus TEXT et PDF.",
        )

    require_content_allowed_for_user(
        db,
        current_user,
        content,
    )

    is_paid_book = (
        normalize_content_type(content.content_type) == "LIVRE"
        and (content.price_xaf or 0) > 0
    )

    if is_paid_book:
        require_book_purchase_access(
            db,
            current_user,
            content,
        )
    elif content.is_premium and current_user.role == "ELEVE":
        require_premium_access(
            db,
            current_user.id,
        )

    return content


@router.post("/content-chat")
def ask_about_content(
    payload: ContentAIRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    question = payload.question.strip()

    if len(question) < 3:
        raise HTTPException(
            status_code=400,
            detail="Question trop courte.",
        )

    # Vérification du contenu et de ses permissions.
    content = get_accessible_content(
        db,
        current_user,
        payload.content_id,
    )

    is_premium = user_has_active_subscription(
        db,
        current_user.id,
    )

    daily_limit = 50 if is_premium else 3
    usage_date = get_server_date()

    # Verrou PostgreSQL pour empêcher deux requêtes simultanées
    # de dépasser le quota journalier.
    lock_key = f"gansekou-content-ai:{current_user.id}:{usage_date}"

    try:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": lock_key},
        )

        usage = (
            db.query(AIUsageLog)
            .filter(
                AIUsageLog.user_id == current_user.id,
                AIUsageLog.usage_date == usage_date,
            )
            .with_for_update()
            .first()
        )

        used = usage.request_count if usage else 0

        if used >= daily_limit:
            db.rollback()

            raise HTTPException(
                status_code=429,
                detail={
                    "code": "DAILY_AI_QUOTA_EXCEEDED",
                    "message": (
                        f"Vous avez atteint votre limite de "
                        f"{daily_limit} questions IA aujourd'hui."
                    ),
                    "daily_limit": daily_limit,
                    "used": used,
                    "remaining": 0,
                    "is_premium": is_premium,
                },
            )

        # Le contenu est récupéré depuis la base de données.
        # Le mobile n'envoie jamais le texte du document.
        context = get_content_context(content)

        answer = ask_ai_about_content(
            question=question,
            content=content,
            context=context,
            language=payload.language.upper(),
        )

        # Le quota est consommé uniquement après une réponse réussie.
        if usage:
            usage.request_count += 1
            usage.model_used = "content-contextual-ai"
        else:
            usage = AIUsageLog(
                user_id=current_user.id,
                usage_date=usage_date,
                request_count=1,
                model_used="content-contextual-ai",
            )
            db.add(usage)

        db.commit()

        used += 1

        return {
            "answer": answer,
            "content_id": str(content.id),
            "is_premium": is_premium,
            "daily_limit": daily_limit,
            "used": used,
            "remaining": max(0, daily_limit - used),
            "usage_date": usage_date.isoformat(),
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Une erreur est survenue pendant le traitement de votre question.",
        )
