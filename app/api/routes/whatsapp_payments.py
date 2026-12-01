import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.security import get_current_user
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
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User


router = APIRouter()


class BookWhatsAppRequest(BaseModel):
    content_id: uuid.UUID


class SubscriptionWhatsAppRequest(BaseModel):
    plan_id: uuid.UUID


def whatsapp_number() -> str:
    number = "".join(
        char
        for char in settings.WHATSAPP_BUSINESS_NUMBER
        if char.isdigit()
    )

    if not number:
        raise HTTPException(
            status_code=500,
            detail="Le numéro WhatsApp GANSEKOU n'est pas configuré.",
        )

    return number


def whatsapp_link(message: str) -> str:
    return (
        f"https://wa.me/{whatsapp_number()}"
        f"?text={quote(message, safe='')}"
    )


def user_label(user: User) -> str:
    return " ".join(
        part
        for part in [user.prenom, user.nom]
        if part
    ).strip() or "Utilisateur GANSEKOU"


def book_title(book: Content, language: str | None) -> str:
    translations = book.translations or []

    if language:
        preferred = next(
            (
                translation
                for translation in translations
                if translation.language.upper() == language.upper()
            ),
            None,
        )

        if preferred:
            return preferred.title

    if translations:
        return translations[0].title

    return f"Livre {book.id}"


def book_order_response(
    order: BookPurchaseOrder,
    book: Content,
    user: User,
) -> dict:

    title = book_title(
        book,
        user.preferred_language,
    )

    message = (
        "Bonjour GANSEKOU,\n\n"
        "Je souhaite acheter ce livre :\n"
        f"Livre : {title}\n"
        f"Prix : {order.amount_xaf:,} FCFA\n"
        f"Référence : {order.external_reference}\n"
        f"Nom : {user_label(user)}\n"
        f"Compte : {user.email or user.phone or str(user.id)}\n\n"
        "Merci de m'indiquer les modalités de paiement."
    )

    return {
        "request_type": "BOOK_PURCHASE",
        "order_id": str(order.id),
        "external_reference": order.external_reference,
        "status": order.status,
        "amount_xaf": order.amount_xaf,
        "currency": order.currency,
        "whatsapp_number": whatsapp_number(),
        "whatsapp_message": message,
        "whatsapp_url": whatsapp_link(message),
        "book": {
            "id": str(book.id),
            "title": title,
            "price_xaf": book.price_xaf,
        },
    }


def subscription_request_response(
    payment_request: SubscriptionPaymentRequest,
    plan: SubscriptionPlan,
    user: User,
) -> dict:

    message = (
        "Bonjour GANSEKOU,\n\n"
        "Je souhaite souscrire à un abonnement Premium :\n"
        f"Formule : {plan.name}\n"
        f"Durée : {payment_request.duration_days} jours\n"
        f"Prix : {payment_request.amount_xaf:,} FCFA\n"
        f"Référence : {payment_request.external_reference}\n"
        f"Nom : {user_label(user)}\n"
        f"Compte : {user.email or user.phone or str(user.id)}\n\n"
        "Merci de m'indiquer les modalités de paiement."
    )

    return {
        "request_type": "SUBSCRIPTION",
        "request_id": str(payment_request.id),
        "external_reference": payment_request.external_reference,
        "status": payment_request.status,
        "amount_xaf": payment_request.amount_xaf,
        "currency": payment_request.currency,
        "whatsapp_number": whatsapp_number(),
        "whatsapp_message": message,
        "whatsapp_url": whatsapp_link(message),
        "plan": {
            "id": str(plan.id),
            "code": plan.code,
            "name": plan.name,
            "duration_days": payment_request.duration_days,
            "period": plan.period,
            "price_xaf": payment_request.amount_xaf,
        },
    }


# ============================================================
# LIVRES : CRÉER UNE DEMANDE WHATSAPP
# ============================================================

@router.post("/books", status_code=201)
def create_book_whatsapp_order(
    payload: BookWhatsAppRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    book = (
        db.query(Content)
        .options(joinedload(Content.translations))
        .filter(
            Content.id == payload.content_id,
            Content.status == "APPROVED",
        )
        .first()
    )

    if book is None:
        raise HTTPException(
            status_code=404,
            detail="Livre introuvable ou indisponible.",
        )

    if normalize_content_type(book.content_type) != "LIVRE":
        raise HTTPException(
            status_code=400,
            detail="Ce contenu n'est pas un livre.",
        )

    if book.price_xaf <= 0:
        raise HTTPException(
            status_code=400,
            detail="Ce livre ne nécessite pas d'achat individuel.",
        )

    # Vérifier si le livre appartient déjà à l'utilisateur.
    entitlement = (
        db.query(BookEntitlement)
        .filter(
            BookEntitlement.user_id == current_user.id,
            BookEntitlement.content_id == book.id,
            BookEntitlement.revoked_at.is_(None),
        )
        .first()
    )

    if entitlement:
        raise HTTPException(
            status_code=409,
            detail="Vous possédez déjà ce livre.",
        )

    # Réutiliser une commande WhatsApp encore en attente.
    existing = (
        db.query(BookPurchaseOrder)
        .filter(
            BookPurchaseOrder.user_id == current_user.id,
            BookPurchaseOrder.content_id == book.id,
            BookPurchaseOrder.status == "PENDING",
            BookPurchaseOrder.payment_method == "WHATSAPP",
        )
        .order_by(BookPurchaseOrder.created_at.desc())
        .first()
    )

    if existing:
        return book_order_response(
            existing,
            book,
            current_user,
        )

    order = BookPurchaseOrder(
        user_id=current_user.id,
        content_id=book.id,
        amount_xaf=book.price_xaf,
        currency="XAF",
        payment_method="WHATSAPP",
        provider="WHATSAPP",
        status="PENDING",
        external_reference=(
            f"GAN-LIV-{uuid.uuid4().hex[:16].upper()}"
        ),
    )

    db.add(order)
    db.commit()
    db.refresh(order)

    return book_order_response(
        order,
        book,
        current_user,
    )


# ============================================================
# ABONNEMENTS : CRÉER UNE DEMANDE WHATSAPP
# ============================================================

@router.post("/subscriptions", status_code=201)
def create_subscription_whatsapp_request(
    payload: SubscriptionWhatsAppRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    plan = (
        db.query(SubscriptionPlan)
        .filter(
            SubscriptionPlan.id == payload.plan_id,
            SubscriptionPlan.is_active.is_(True),
            SubscriptionPlan.is_premium.is_(True),
        )
        .first()
    )

    if plan is None:
        raise HTTPException(
            status_code=404,
            detail="Formule Premium introuvable ou indisponible.",
        )

    if plan.price_xaf <= 0 or plan.duration_days <= 0:
        raise HTTPException(
            status_code=400,
            detail="Les paramètres tarifaires de cette formule sont invalides.",
        )

    # Réutiliser une demande identique encore en attente.
    existing = (
        db.query(SubscriptionPaymentRequest)
        .filter(
            SubscriptionPaymentRequest.user_id == current_user.id,
            SubscriptionPaymentRequest.plan_id == plan.id,
            SubscriptionPaymentRequest.status == "PENDING",
        )
        .order_by(
            SubscriptionPaymentRequest.created_at.desc()
        )
        .first()
    )

    if existing:
        return subscription_request_response(
            existing,
            plan,
            current_user,
        )

    payment_request = SubscriptionPaymentRequest(
        user_id=current_user.id,
        plan_id=plan.id,
        amount_xaf=plan.price_xaf,
        duration_days=plan.duration_days,
        currency="XAF",
        payment_method="WHATSAPP",
        status="PENDING",
        external_reference=(
            f"GAN-SUB-{uuid.uuid4().hex[:16].upper()}"
        ),
    )

    db.add(payment_request)
    db.commit()
    db.refresh(payment_request)

    return subscription_request_response(
        payment_request,
        plan,
        current_user,
    )


# ============================================================
# MES COMMANDES DE LIVRES
# ============================================================

@router.get("/books/me")
def get_my_book_purchase_orders(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    orders = (
        db.query(BookPurchaseOrder)
        .options(
            joinedload(BookPurchaseOrder.content)
            .joinedload(Content.translations)
        )
        .filter(
            BookPurchaseOrder.user_id == current_user.id
        )
        .order_by(
            BookPurchaseOrder.created_at.desc()
        )
        .all()
    )

    return [
        {
            "order_id": str(order.id),
            "content_id": str(order.content_id),
            "title": book_title(
                order.content,
                current_user.preferred_language,
            ),
            "amount_xaf": order.amount_xaf,
            "currency": order.currency,
            "external_reference": order.external_reference,
            "status": order.status,
            "created_at": order.created_at,
            "paid_at": order.paid_at,
        }
        for order in orders
    ]


# ============================================================
# MES DEMANDES D'ABONNEMENT
# ============================================================

@router.get("/subscriptions/me")
def get_my_subscription_payment_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    requests = (
        db.query(SubscriptionPaymentRequest)
        .options(
            joinedload(SubscriptionPaymentRequest.plan)
        )
        .filter(
            SubscriptionPaymentRequest.user_id == current_user.id
        )
        .order_by(
            SubscriptionPaymentRequest.created_at.desc()
        )
        .all()
    )

    return [
        {
            "request_id": str(item.id),
            "plan_id": str(item.plan_id),
            "plan_name": item.plan.name if item.plan else None,
            "amount_xaf": item.amount_xaf,
            "currency": item.currency,
            "external_reference": item.external_reference,
            "status": item.status,
            "created_at": item.created_at,
            "confirmed_at": item.confirmed_at,
        }
        for item in requests
    ]
