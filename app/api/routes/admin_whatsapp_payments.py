import uuid
from datetime import datetime, timezone, timedelta

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    BackgroundTasks,
)
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.exc import IntegrityError

from app.core.security import require_roles
from app.core.content_access import normalize_content_type
from app.database.session import get_db

from app.models.book_purchase_order import (
    BookEntitlement,
    BookPurchaseOrder,
)
from app.models.content import Content
from app.models.subscription_payment_request import (
    SubscriptionPaymentRequest,
)
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.services.user_notification_service import (
    create_user_notification,
    dispatch_user_notification,
)

router = APIRouter()

ADMIN_ROLES = ["ADMIN", "ADMINISTRATEUR", "PROMOTEUR"]


class PaymentReviewRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


def now_utc():
    return datetime.now(timezone.utc)


def as_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def user_payload(user):
    if user is None:
        return None

    return {
        "id": str(user.id),
        "name": f"{user.prenom} {user.nom}".strip(),
        "email": user.email,
        "phone": user.phone,
        "role": user.role,
    }


def book_title(content):
    if content is None:
        return None

    translations = content.translations or []

    french = next(
        (
            item
            for item in translations
            if item.language.upper() == "FR"
        ),
        None,
    )

    if french:
        return french.title

    return translations[0].title if translations else None


def validate_status(value, allowed):
    if value is None:
        return None

    normalized = value.upper()

    if normalized not in allowed:
        raise HTTPException(
            status_code=400,
            detail="Filtre de statut invalide.",
        )

    return normalized


# ============================================================
# LISTE ADMINISTRATIVE DES COMMANDES DE LIVRES
# GET /payments/whatsapp/admin/books
# ============================================================

@router.get("/books")
def list_book_payment_requests(
    status: str | None = Query(default="PENDING"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_roles(ADMIN_ROLES)),
):
    del current_admin

    status = validate_status(
        status,
        {"PENDING", "PAID", "FAILED", "CANCELLED", "REFUNDED"},
    )

    query = (
        db.query(BookPurchaseOrder)
        .options(
            joinedload(BookPurchaseOrder.user),
            joinedload(BookPurchaseOrder.content).joinedload(
                Content.translations
            ),
            joinedload(BookPurchaseOrder.confirmed_by),
            joinedload(BookPurchaseOrder.reviewed_by),
        )
        .filter(
            BookPurchaseOrder.payment_method == "WHATSAPP"
        )
    )

    if status:
        query = query.filter(BookPurchaseOrder.status == status)

    orders = (
        query
        .order_by(BookPurchaseOrder.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return {
        "items": [
            {
                "order_id": str(order.id),
                "external_reference": order.external_reference,
                "status": order.status,
                "amount_xaf": order.amount_xaf,
                "currency": order.currency,
                "created_at": order.created_at,
                "paid_at": order.paid_at,
                "admin_note": order.admin_note,
                "user": user_payload(order.user),
                "book": {
                    "id": str(order.content_id),
                    "title": book_title(order.content),
                    "content_type": (
                        order.content.content_type
                        if order.content else None
                    ),
                },
                "confirmed_by": user_payload(order.confirmed_by),
                "reviewed_by": user_payload(order.reviewed_by),
                "reviewed_at": order.reviewed_at,
            }
            for order in orders
        ],
        "limit": limit,
        "offset": offset,
    }


# ============================================================
# CONFIRMER UN ACHAT DE LIVRE
# POST /payments/whatsapp/admin/books/{id}/confirm
# ============================================================

@router.post("/books/{order_id}/confirm")
def confirm_book_payment(
    order_id: uuid.UUID,
    payload: PaymentReviewRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_roles(ADMIN_ROLES)),
):
    order = (
        db.query(BookPurchaseOrder)
        .filter(BookPurchaseOrder.id == order_id)
        .with_for_update()
        .first()
    )

    if order is None:
        raise HTTPException(
            status_code=404,
            detail="Commande introuvable.",
        )

    if order.payment_method != "WHATSAPP":
        raise HTTPException(
            status_code=400,
            detail="Cette commande ne relève pas du paiement WhatsApp.",
        )

    # Idempotence : ne pas attribuer deux fois le même droit.
    if order.status == "PAID":
        entitlement = (
            db.query(BookEntitlement)
            .filter(
                BookEntitlement.user_id == order.user_id,
                BookEntitlement.content_id == order.content_id,
                BookEntitlement.revoked_at.is_(None),
            )
            .first()
        )

        if entitlement:
            return {
                "order_id": str(order.id),
                "status": "PAID",
                "already_confirmed": True,
            }

        raise HTTPException(
            status_code=409,
            detail="Commande payée sans droit d'accès actif. Vérification requise.",
        )

    if order.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail=f"Commande non confirmable : {order.status}.",
        )

    # Verrouiller le contenu pour éviter deux validations concurrentes.
    content = (
        db.query(Content)
        .filter(Content.id == order.content_id)
        .with_for_update()
        .first()
    )

    if (
        content is None
        or normalize_content_type(content.content_type) != "LIVRE"
    ):
        raise HTTPException(
            status_code=409,
            detail="Le contenu associé n'est plus un livre valide.",
        )

    entitlement = (
        db.query(BookEntitlement)
        .filter(
            BookEntitlement.user_id == order.user_id,
            BookEntitlement.content_id == order.content_id,
        )
        .with_for_update()
        .first()
    )

    now = now_utc()

    if entitlement and entitlement.revoked_at is None:
        raise HTTPException(
            status_code=409,
            detail="Cet utilisateur possède déjà ce livre.",
        )

    try:
        if entitlement:
            # Réactiver un droit précédemment révoqué.
            entitlement.order_id = order.id
            entitlement.revoked_at = None
            entitlement.granted_at = now
        else:
            db.add(
                BookEntitlement(
                    user_id=order.user_id,
                    content_id=order.content_id,
                    order_id=order.id,
                    granted_at=now,
                )
            )

        order.status = "PAID"
        order.paid_at = now
        order.confirmed_by_id = current_admin.id
        order.reviewed_by_id = current_admin.id
        order.reviewed_at = now

        if payload.note is not None:
            order.admin_note = payload.note
        notification = create_user_notification(
            db,
            user_id=order.user_id,
            title="Achat confirmé",
            message="Votre paiement a été confirmé. Vous avez maintenant accès à votre livre dans GANSEKOU.",
            type_="BOOK_PURCHASE_CONFIRMED",
            data={
                "order_id": str(order.id),
                "content_id": str(order.content_id),
                "status": "PAID",
            },
        )
        # La commande et le droit sont validés ensemble.
        db.commit()

        dispatch_user_notification(
            background_tasks,
            notification,
        )

        return {
            "order_id": str(order.id),
            "external_reference": order.external_reference,
            "status": "PAID",
            "entitlement_granted": True,
            "granted_at": now.isoformat(),
        }

    except IntegrityError as exc:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Conflit lors de l'attribution du droit d'accès.",
        ) from exc

    except Exception:
        db.rollback()
        raise


# ============================================================
# REFUSER UN ACHAT DE LIVRE
# POST /payments/whatsapp/admin/books/{id}/reject
# ============================================================

@router.post("/books/{order_id}/reject")
def reject_book_payment(
    order_id: uuid.UUID,
    payload: PaymentReviewRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_roles(ADMIN_ROLES)),
):
    order = (
        db.query(BookPurchaseOrder)
        .filter(BookPurchaseOrder.id == order_id)
        .with_for_update()
        .first()
    )

    if order is None:
        raise HTTPException(
            status_code=404,
            detail="Commande introuvable.",
        )

    if order.payment_method != "WHATSAPP":
        raise HTTPException(
            status_code=400,
            detail="Cette commande ne relève pas du paiement WhatsApp.",
        )

    if order.status == "FAILED":
        return {
            "order_id": str(order.id),
            "status": "FAILED",
            "already_rejected": True,
        }

    if order.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail=f"Commande non refusable : {order.status}.",
        )

    now = now_utc()

    order.status = "FAILED"
    order.reviewed_by_id = current_admin.id
    order.reviewed_at = now
    order.admin_note = (
        payload.note
        or "Demande refusée par l'administration."
    )

    notification = create_user_notification(
        db,
        user_id=order.user_id,
        title="Paiement du livre refusé",
        message=(
            "Votre demande d'achat du livre a été refusée. "
            "Consultez les détails de votre commande ou contactez "
            "l'administration pour obtenir des précisions."
        ),
        type_="BOOK_PURCHASE_REJECTED",
        data={
            "order_id": str(order.id),
            "content_id": str(order.content_id),
            "status": "FAILED",
            "reason": order.admin_note,
        },
    )

    db.commit()

    dispatch_user_notification(
        background_tasks,
        notification,
    )

    return {
        "order_id": str(order.id),
        "status": "FAILED",
        "reviewed_at": now.isoformat(),
    }


# ============================================================
# LISTE ADMINISTRATIVE DES DEMANDES D'ABONNEMENT
# GET /payments/whatsapp/admin/subscriptions
# ============================================================

@router.get("/subscriptions")
def list_subscription_payment_requests(
    status: str | None = Query(default="PENDING"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_roles(ADMIN_ROLES)),
):
    del current_admin

    status = validate_status(
        status,
        {"PENDING", "PAID", "REJECTED", "CANCELLED"},
    )

    query = (
        db.query(SubscriptionPaymentRequest)
        .options(
            joinedload(SubscriptionPaymentRequest.user),
            joinedload(SubscriptionPaymentRequest.plan),
            joinedload(SubscriptionPaymentRequest.confirmed_by),
            joinedload(SubscriptionPaymentRequest.reviewed_by),
        )
        .filter(
            SubscriptionPaymentRequest.payment_method == "WHATSAPP"
        )
    )

    if status:
        query = query.filter(
            SubscriptionPaymentRequest.status == status
        )

    requests = (
        query
        .order_by(SubscriptionPaymentRequest.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return {
        "items": [
            {
                "request_id": str(item.id),
                "external_reference": item.external_reference,
                "status": item.status,
                "amount_xaf": item.amount_xaf,
                "currency": item.currency,
                "duration_days": item.duration_days,
                "created_at": item.created_at,
                "confirmed_at": item.confirmed_at,
                "admin_note": item.admin_note,
                "user": user_payload(item.user),
                "plan": {
                    "id": str(item.plan_id),
                    "code": item.plan.code if item.plan else None,
                    "name": item.plan.name if item.plan else None,
                    "period": item.plan.period if item.plan else None,
                },
                "confirmed_by": user_payload(item.confirmed_by),
                "reviewed_by": user_payload(item.reviewed_by),
                "reviewed_at": item.reviewed_at,
            }
            for item in requests
        ],
        "limit": limit,
        "offset": offset,
    }


# ============================================================
# CONFIRMER UN ABONNEMENT
# POST /payments/whatsapp/admin/subscriptions/{id}/confirm
# ============================================================

@router.post("/subscriptions/{request_id}/confirm")
def confirm_subscription_payment(
    request_id: uuid.UUID,
    payload: PaymentReviewRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_roles(ADMIN_ROLES)),
):
    payment_request = (
        db.query(SubscriptionPaymentRequest)
        .filter(SubscriptionPaymentRequest.id == request_id)
        .with_for_update()
        .first()
    )

    if payment_request is None:
        raise HTTPException(
            status_code=404,
            detail="Demande d'abonnement introuvable.",
        )

    if payment_request.payment_method != "WHATSAPP":
        raise HTTPException(
            status_code=400,
            detail="Cette demande ne relève pas du paiement WhatsApp.",
        )

    if payment_request.status == "PAID":
        return {
            "request_id": str(payment_request.id),
            "status": "PAID",
            "already_confirmed": True,
        }

    if payment_request.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail=f"Demande non confirmable : {payment_request.status}.",
        )

    target_user = (
        db.query(User)
        .filter(User.id == payment_request.user_id)
        .with_for_update()
        .first()
    )

    if target_user is None:
        raise HTTPException(
            status_code=404,
            detail="Utilisateur associé introuvable.",
        )

    plan = payment_request.plan

    if plan is None or payment_request.duration_days <= 0:
        raise HTTPException(
            status_code=409,
            detail="Les paramètres de cette demande sont invalides.",
        )

    now = now_utc()

    active_subscriptions = (
        db.query(UserSubscription)
        .filter(
            UserSubscription.user_id == target_user.id,
            UserSubscription.status == "ACTIVE",
        )
        .order_by(UserSubscription.expires_at.desc())
        .with_for_update()
        .all()
    )

    current_active = next(
        (
            sub
            for sub in active_subscriptions
            if as_utc(sub.expires_at) > now
        ),
        None,
    )

    # Conserver un seul abonnement actif.
    for subscription in active_subscriptions:
        if subscription is not current_active:
            subscription.status = "EXPIRED"

    if current_active:
        current_active.expires_at = (
            as_utc(current_active.expires_at)
            + timedelta(days=payment_request.duration_days)
        )
        current_active.plan_id = plan.id
        current_active.status = "ACTIVE"
        current_active.auto_renew = False

        activated_subscription = current_active

    else:
        activated_subscription = UserSubscription(
            user_id=target_user.id,
            plan_id=plan.id,
            status="ACTIVE",
            starts_at=now,
            expires_at=now + timedelta(
                days=payment_request.duration_days
            ),
            auto_renew=False,
        )

        db.add(activated_subscription)

    payment_request.status = "PAID"
    payment_request.confirmed_by_id = current_admin.id
    payment_request.confirmed_at = now
    payment_request.reviewed_by_id = current_admin.id
    payment_request.reviewed_at = now

    if payload.note is not None:
        payment_request.admin_note = payload.note

    
    try:
        db.flush()

        # Calculer les dates AVANT de construire la notification.
        starts_at = as_utc(activated_subscription.starts_at)
        expires_at = as_utc(activated_subscription.expires_at)

        language = (
            "EN"
            if getattr(target_user, "preferred_language", "FR") == "EN"
            else "FR"
        )

        notification = create_user_notification(
            db,
            user_id=target_user.id,
            title=(
                "Premium subscription activated"
                if language == "EN"
                else "Abonnement Premium activé"
            ),
            message=(
                "Your Premium subscription is now active. Enjoy all your benefits!"
                if language == "EN"
                else "Votre abonnement Premium est maintenant actif. Profitez de tous vos avantages !"
            ),
            type_="SUBSCRIPTION_ACTIVATED",
            language=language,
            data={
                "subscription_id": str(activated_subscription.id),
                "plan_id": str(plan.id),
                "status": "ACTIVE",
                "expires_at": expires_at.isoformat(),
            },
        )

        # Valider ensemble le paiement, l'abonnement et la notification.
        db.commit()

        # Envoyer les notifications uniquement après le commit.
        dispatch_user_notification(
            background_tasks,
            notification,
        )

        return {
            "request_id": str(payment_request.id),
            "external_reference": payment_request.external_reference,
            "status": "PAID",
            "subscription_activated": True,
            "user_id": str(target_user.id),
            "plan_id": str(plan.id),
            "starts_at": starts_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "confirmed_by_id": str(current_admin.id),
        }

    except Exception:
        db.rollback()
        raise



# ============================================================
# REFUSER UNE DEMANDE D'ABONNEMENT
# POST /payments/whatsapp/admin/subscriptions/{id}/reject
# ============================================================

@router.post("/subscriptions/{request_id}/reject")
def reject_subscription_payment(
    request_id: uuid.UUID,
    payload: PaymentReviewRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_roles(ADMIN_ROLES)),
):
    payment_request = (
        db.query(SubscriptionPaymentRequest)
        .filter(SubscriptionPaymentRequest.id == request_id)
        .with_for_update()
        .first()
    )

    if payment_request is None:
        raise HTTPException(
            status_code=404,
            detail="Demande d'abonnement introuvable.",
        )

    if payment_request.payment_method != "WHATSAPP":
        raise HTTPException(
            status_code=400,
            detail="Cette demande ne relève pas du paiement WhatsApp.",
        )

    if payment_request.status == "REJECTED":
        return {
            "request_id": str(payment_request.id),
            "status": "REJECTED",
            "already_rejected": True,
        }

    if payment_request.status != "PENDING":
        raise HTTPException(
            status_code=409,
            detail=f"Demande non refusable : {payment_request.status}.",
        )

    now = now_utc()

    payment_request.status = "REJECTED"
    payment_request.reviewed_by_id = current_admin.id
    payment_request.reviewed_at = now
    payment_request.admin_note = (
        payload.note
        or "Demande refusée par l'administration."
    )

    notification = create_user_notification(
        db,
        user_id=payment_request.user_id,
        title="Demande Premium refusée",
        message=(
            "Votre demande d'abonnement Premium a été refusée. "
            "Consultez le motif ou contactez l'administration "
            "pour obtenir plus d'informations."
        ),
        type_="SUBSCRIPTION_REJECTED",
        data={
            "request_id": str(payment_request.id),
            "status": "REJECTED",
            "reason": payment_request.admin_note,
        },
    )

    db.commit()

    dispatch_user_notification(
        background_tasks,
        notification,
    )

    return {
        "request_id": str(payment_request.id),
        "status": "REJECTED",
        "reviewed_at": now.isoformat(),
    }
