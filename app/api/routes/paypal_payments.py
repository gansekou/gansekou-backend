
import uuid
from datetime import datetime, timezone, timedelta
from decimal import Decimal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import get_current_user
from app.core.content_access import (
    normalize_content_type,
    require_content_allowed_for_user,
)
from app.database.session import get_db

from app.models.user import User
from app.models.content import Content
from app.models.book_purchase_order import (
    BookPurchaseOrder,
    BookEntitlement,
)
from app.models.payment_transaction import PaymentTransaction
from app.models.subscription_plan import SubscriptionPlan
from app.models.user_subscription import UserSubscription

from app.services.paypal_service import paypal_service
from app.services.user_notification_service import (
    create_user_notification,
    dispatch_user_notification,
)

router = APIRouter()


class BookPaymentRequest(BaseModel):
    content_id: uuid.UUID


class SubscriptionPaymentRequest(BaseModel):
    plan_id: uuid.UUID


def _approval_response(order, approval_url, amount_eur, amount_xaf):
    if not approval_url:
        raise HTTPException(
            status_code=502,
            detail="PayPal n'a pas retourné de lien de paiement.",
        )

    return {
        "provider": "PAYPAL",
        "status": "PENDING",
        "approval_url": approval_url,
        "paypal_order_id": order["id"],
        "amount_xaf": amount_xaf,
        "paypal_amount": amount_eur,
        "paypal_currency": settings.PAYPAL_CURRENCY,
    }


def _paypal_amount_matches(
    paypal_order: dict,
    expected_amount: str,
    expected_reference: str,
) -> bool:
    units = paypal_order.get("purchase_units") or []
    if len(units) != 1:
        return False

    unit = units[0]
    amount = unit.get("amount") or {}

    if unit.get("custom_id") != expected_reference:
        return False

    if unit.get("invoice_id") != expected_reference:
        return False

    if amount.get("currency_code") != settings.PAYPAL_CURRENCY:
        return False

    try:
        received = Decimal(str(amount.get("value")))
        expected = Decimal(expected_amount)
    except Exception:
        return False

    return received == expected


def _capture_details(capture_response: dict):
    for unit in capture_response.get("purchase_units", []):
        payments = unit.get("payments") or {}
        for capture in payments.get("captures", []):
            if capture.get("status") == "COMPLETED":
                return capture
    return None


def _capture_matches(capture: dict, expected_amount: str) -> bool:
    amount = capture.get("amount") or {}

    if amount.get("currency_code") != settings.PAYPAL_CURRENCY:
        return False

    try:
        return Decimal(str(amount.get("value"))) == Decimal(expected_amount)
    except Exception:
        return False


def _create_entitlement(
    db: Session,
    order: BookPurchaseOrder,
):
    entitlement = (
        db.query(BookEntitlement)
        .filter(
            BookEntitlement.user_id == order.user_id,
            BookEntitlement.content_id == order.content_id,
        )
        .with_for_update()
        .first()
    )

    if entitlement:
        if entitlement.revoked_at is not None:
            entitlement.revoked_at = None
            entitlement.order_id = order.id
            entitlement.granted_at = datetime.now(timezone.utc)
        return entitlement

    entitlement = BookEntitlement(
        user_id=order.user_id,
        content_id=order.content_id,
        order_id=order.id,
    )
    db.add(entitlement)
    return entitlement


def _activate_paypal_subscription(
    db: Session,
    transaction: PaymentTransaction,
):
    if transaction.status == "SUCCESS":
        return

    plan = (
        db.query(SubscriptionPlan)
        .filter(SubscriptionPlan.id == transaction.plan_id)
        .first()
    )

    if not plan:
        raise HTTPException(
            status_code=404,
            detail="Formule Premium introuvable.",
        )

    duration = transaction.duration_days
    if not duration or duration <= 0:
        raise HTTPException(
            status_code=409,
            detail="Durée de l'abonnement non enregistrée.",
        )

    now = datetime.now(timezone.utc)

    active_subscriptions = (
        db.query(UserSubscription)
        .filter(
            UserSubscription.user_id == transaction.user_id,
            UserSubscription.status == "ACTIVE",
        )
        .with_for_update()
        .all()
    )

    for subscription in active_subscriptions:
        subscription.status = "EXPIRED"

    db.add(
        UserSubscription(
            user_id=transaction.user_id,
            plan_id=plan.id,
            status="ACTIVE",
            starts_at=now,
            expires_at=now + timedelta(days=duration),
        )
    )

    transaction.status = "SUCCESS"


# ============================================================
# ACHAT D'UN LIVRE
# ============================================================

@router.post("/books", status_code=201)
async def create_paypal_book_order(
    payload: BookPaymentRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    book = (
        db.query(Content)
        .filter(
            Content.id == payload.content_id,
            Content.status == "APPROVED",
        )
        .first()
    )

    if not book:
        raise HTTPException(
            status_code=404,
            detail="Livre introuvable ou indisponible.",
        )

    if normalize_content_type(book.content_type) != "LIVRE":
        raise HTTPException(
            status_code=400,
            detail="Ce contenu n'est pas un livre.",
        )
    require_content_allowed_for_user(
        db,
        current_user,
        book,
    )

    if book.price_xaf <= 0:
        raise HTTPException(
            status_code=400,
            detail="Ce livre ne nécessite pas d'achat individuel.",
        )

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

    existing = (
        db.query(BookPurchaseOrder)
        .filter(
            BookPurchaseOrder.user_id == current_user.id,
            BookPurchaseOrder.content_id == book.id,
            BookPurchaseOrder.status == "PENDING",
            BookPurchaseOrder.payment_method == "PAYPAL",
        )
        .order_by(BookPurchaseOrder.created_at.desc())
        .first()
    )

    if existing and existing.paypal_approval_url:
        return {
            "provider": "PAYPAL",
            "order_id": str(existing.id),
            "paypal_order_id": existing.paypal_order_id,
            "approval_url": existing.paypal_approval_url,
            "status": existing.status,
            "amount_xaf": existing.amount_xaf,
            "paypal_amount": existing.paypal_amount,
            "paypal_currency": existing.paypal_currency,
        }

    amount_xaf = book.price_xaf
    amount_eur = paypal_service.xaf_to_eur(amount_xaf)
    reference = f"GAN-LIV-{uuid.uuid4().hex[:20].upper()}"

    order = BookPurchaseOrder(
        user_id=current_user.id,
        content_id=book.id,
        amount_xaf=amount_xaf,
        currency="XAF",
        payment_method="PAYPAL",
        provider="PAYPAL",
        status="PENDING",
        external_reference=reference,
        paypal_amount=amount_eur,
        paypal_currency=settings.PAYPAL_CURRENCY,
    )

    db.add(order)
    db.commit()
    db.refresh(order)

    try:
        paypal_order = await paypal_service.create_order(
            amount_eur=amount_eur,
            reference=reference,
            description=f"Achat du livre GANSEKOU {book.id}",
            request_id=reference,
        )
        approval_url = paypal_service.approval_url(paypal_order)

        if not approval_url:
            raise RuntimeError("Lien d'approbation PayPal absent.")

        order.paypal_order_id = paypal_order["id"]
        order.paypal_approval_url = approval_url
        db.commit()
        db.refresh(order)

    except Exception as exc:
        order.status = "FAILED"
        order.admin_note = "Échec initialisation PayPal."
        db.commit()
        raise HTTPException(
            status_code=502,
            detail="Impossible d'initialiser le paiement PayPal.",
        ) from exc

    return {
        "provider": "PAYPAL",
        "order_id": str(order.id),
        "paypal_order_id": order.paypal_order_id,
        "approval_url": order.paypal_approval_url,
        "status": order.status,
        "amount_xaf": order.amount_xaf,
        "paypal_amount": order.paypal_amount,
        "paypal_currency": order.paypal_currency,
    }


@router.post("/books/{order_id}/capture")
async def capture_paypal_book_order(
    order_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    order = (
        db.query(BookPurchaseOrder)
        .filter(
            BookPurchaseOrder.id == order_id,
            BookPurchaseOrder.user_id == current_user.id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        raise HTTPException(status_code=404, detail="Commande introuvable.")

    if order.status == "PAID":
        return {
            "status": "PAID",
            "message": "Livre déjà acheté.",
            "content_id": str(order.content_id),
            "permanent_access": True,
        }

    if (
        order.provider != "PAYPAL"
        or not order.paypal_order_id
        or not order.paypal_amount
        or not order.paypal_currency
    ):
        raise HTTPException(
            status_code=409,
            detail="Commande PayPal incomplète.",
        )

    try:
        remote_order = await paypal_service.get_order(
            order.paypal_order_id
        )

        if not _paypal_amount_matches(
            remote_order,
            order.paypal_amount,
            order.external_reference,
        ):
            raise HTTPException(
                status_code=409,
                detail="Les informations du paiement PayPal ne correspondent pas.",
            )

        if remote_order.get("status") == "COMPLETED":
            capture = _capture_details(remote_order)
        elif remote_order.get("status") == "APPROVED":
            capture_response = await paypal_service.capture_order(
                order.paypal_order_id,
                f"CAP-{order.external_reference}",
            )
            capture = _capture_details(capture_response)
        else:
            raise HTTPException(
                status_code=409,
                detail="Le paiement PayPal n'a pas été approuvé.",
            )

        if not capture or not _capture_matches(
            capture,
            order.paypal_amount,
        ):
            raise HTTPException(
                status_code=409,
                detail="La confirmation du paiement PayPal est invalide.",
            )

        order.status = "PAID"
        order.paypal_capture_id = capture["id"]
        order.provider_reference = capture["id"]
        order.paid_at = datetime.now(timezone.utc)

        _create_entitlement(db, order)

        notification = create_user_notification(
            db,
            user_id=order.user_id,
            title="Achat PayPal confirmé",
            message=(
                "Votre paiement PayPal a été confirmé. "
                "Votre livre est maintenant accessible dans GANSEKOU."
            ),
            type_="BOOK_PURCHASE_CONFIRMED",
            data={
                "order_id": str(order.id),
                "content_id": str(order.content_id),
                "provider": "PAYPAL",
                "status": "PAID",
                "permanent_access": True,
            },
        )

        db.commit()

        dispatch_user_notification(
            background_tasks,
            notification,
        )

        return {
            "status": "PAID",
            "message": "Paiement confirmé. Livre acheté définitivement.",
            "content_id": str(order.content_id),
            "permanent_access": True,
        }

    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=502,
            detail="Impossible de vérifier le paiement PayPal.",
        ) from exc


@router.get("/books/{order_id}")
def get_paypal_book_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    order = (
        db.query(BookPurchaseOrder)
        .filter(
            BookPurchaseOrder.id == order_id,
            BookPurchaseOrder.user_id == current_user.id,
        )
        .first()
    )

    if not order:
        raise HTTPException(status_code=404, detail="Commande introuvable.")

    return {
        "order_id": str(order.id),
        "content_id": str(order.content_id),
        "status": order.status,
        "amount_xaf": order.amount_xaf,
        "payment_method": order.payment_method,
        "permanent_access": order.status == "PAID",
    }


# ============================================================
# ABONNEMENT PREMIUM
# ============================================================

@router.post("/subscriptions", status_code=201)
async def create_paypal_subscription(
    payload: SubscriptionPaymentRequest,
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

    if not plan:
        raise HTTPException(
            status_code=404,
            detail="Formule Premium introuvable ou indisponible.",
        )

    if plan.price_xaf <= 0 or plan.duration_days <= 0:
        raise HTTPException(
            status_code=400,
            detail="Paramètres tarifaires invalides.",
        )

    existing = (
        db.query(PaymentTransaction)
        .filter(
            PaymentTransaction.user_id == current_user.id,
            PaymentTransaction.plan_id == plan.id,
            PaymentTransaction.provider == "PAYPAL",
            PaymentTransaction.status == "PENDING",
        )
        .order_by(PaymentTransaction.created_at.desc())
        .first()
    )

    if existing and existing.paypal_approval_url:
        return {
            "provider": "PAYPAL",
            "transaction_id": str(existing.id),
            "paypal_order_id": existing.paypal_order_id,
            "approval_url": existing.paypal_approval_url,
            "status": existing.status,
            "amount_xaf": existing.amount_xaf,
            "paypal_amount": existing.paypal_amount,
            "paypal_currency": existing.paypal_currency,
            "duration_days": existing.duration_days,
        }

    amount_xaf = plan.price_xaf
    amount_eur = paypal_service.xaf_to_eur(amount_xaf)
    reference = f"GAN-SUB-{uuid.uuid4().hex[:20].upper()}"

    transaction = PaymentTransaction(
        user_id=current_user.id,
        plan_id=plan.id,
        provider="PAYPAL",
        payment_method="PAYPAL",
        external_reference=reference,
        phone_number=None,
        amount_xaf=amount_xaf,
        currency="XAF",
        status="PENDING",
        paypal_amount=amount_eur,
        paypal_currency=settings.PAYPAL_CURRENCY,
        duration_days=plan.duration_days,
    )

    db.add(transaction)
    db.commit()
    db.refresh(transaction)

    try:
        paypal_order = await paypal_service.create_order(
            amount_eur=amount_eur,
            reference=reference,
            description=f"Abonnement GANSEKOU {plan.name}",
            request_id=reference,
        )
        approval_url = paypal_service.approval_url(paypal_order)

        if not approval_url:
            raise RuntimeError("Lien d'approbation PayPal absent.")

        transaction.paypal_order_id = paypal_order["id"]
        transaction.paypal_approval_url = approval_url
        db.commit()
        db.refresh(transaction)

    except Exception as exc:
        transaction.status = "FAILED"
        db.commit()
        raise HTTPException(
            status_code=502,
            detail="Impossible d'initialiser le paiement PayPal.",
        ) from exc

    return {
        "provider": "PAYPAL",
        "transaction_id": str(transaction.id),
        "paypal_order_id": transaction.paypal_order_id,
        "approval_url": transaction.paypal_approval_url,
        "status": transaction.status,
        "amount_xaf": transaction.amount_xaf,
        "paypal_amount": transaction.paypal_amount,
        "paypal_currency": transaction.paypal_currency,
        "duration_days": transaction.duration_days,
    }


@router.post("/subscriptions/{transaction_id}/capture")
async def capture_paypal_subscription(
    transaction_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    transaction = (
        db.query(PaymentTransaction)
        .filter(
            PaymentTransaction.id == transaction_id,
            PaymentTransaction.user_id == current_user.id,
            PaymentTransaction.provider == "PAYPAL",
        )
        .with_for_update()
        .first()
    )

    if not transaction:
        raise HTTPException(
            status_code=404,
            detail="Transaction PayPal introuvable.",
        )

    if transaction.status == "SUCCESS":
        return {
            "status": "SUCCESS",
            "message": "Abonnement déjà activé.",
        }

    if (
        not transaction.paypal_order_id
        or not transaction.paypal_amount
    ):
        raise HTTPException(
            status_code=409,
            detail="Transaction PayPal incomplète.",
        )

    try:
        remote_order = await paypal_service.get_order(
            transaction.paypal_order_id
        )

        if not _paypal_amount_matches(
            remote_order,
            transaction.paypal_amount,
            transaction.external_reference,
        ):
            raise HTTPException(
                status_code=409,
                detail="Les informations du paiement PayPal ne correspondent pas.",
            )

        if remote_order.get("status") == "COMPLETED":
            capture = _capture_details(remote_order)
        elif remote_order.get("status") == "APPROVED":
            capture_response = await paypal_service.capture_order(
                transaction.paypal_order_id,
                f"CAP-{transaction.external_reference}",
            )
            capture = _capture_details(capture_response)
        else:
            raise HTTPException(
                status_code=409,
                detail="Le paiement PayPal n'a pas été approuvé.",
            )

        if not capture or not _capture_matches(
            capture,
            transaction.paypal_amount,
        ):
            raise HTTPException(
                status_code=409,
                detail="La confirmation du paiement PayPal est invalide.",
            )

        transaction.paypal_capture_id = capture["id"]
        transaction.provider_reference = capture["id"]

        _activate_paypal_subscription(db, transaction)

        notification = create_user_notification(
            db,
            user_id=transaction.user_id,
            title="Abonnement Premium activé",
            message=(
                "Votre paiement PayPal a été confirmé. "
                "Votre abonnement Premium GANSEKOU est maintenant actif. "
                "Profitez de tous vos avantages !"
            ),
            type_="SUBSCRIPTION_ACTIVATED",
            data={
                "transaction_id": str(transaction.id),
                "plan_id": str(transaction.plan_id),
                "provider": "PAYPAL",
                "status": "SUCCESS",
                "duration_days": transaction.duration_days,
            },
        )

        db.commit()

        dispatch_user_notification(
            background_tasks,
            notification,
        )

        return {
            "status": "SUCCESS",
            "message": "Paiement confirmé. Abonnement Premium activé.",
            "duration_days": transaction.duration_days,
        }

    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=502,
            detail="Impossible de vérifier le paiement PayPal.",
        ) from exc


@router.get("/subscriptions/{transaction_id}")
def get_paypal_subscription_transaction(
    transaction_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    transaction = (
        db.query(PaymentTransaction)
        .filter(
            PaymentTransaction.id == transaction_id,
            PaymentTransaction.user_id == current_user.id,
            PaymentTransaction.provider == "PAYPAL",
        )
        .first()
    )

    if not transaction:
        raise HTTPException(
            status_code=404,
            detail="Transaction introuvable.",
        )

    return {
        "transaction_id": str(transaction.id),
        "status": transaction.status,
        "amount_xaf": transaction.amount_xaf,
        "paypal_amount": transaction.paypal_amount,
        "paypal_currency": transaction.paypal_currency,
        "duration_days": transaction.duration_days,
    }


# ============================================================
# RETOUR PAYPAL
# ============================================================

@router.get("/return", response_class=HTMLResponse)
def paypal_return():
    return """
    <!doctype html>
    <html lang="fr">
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>GANSEKOU - Paiement</title>
      <body style="font-family:Arial,sans-serif;text-align:center;padding:40px">
        <h2>Retour de PayPal</h2>
        <p>Votre approbation a été reçue.</p>
        <p>Revenez dans GANSEKOU pour finaliser la vérification du paiement.</p>
        <p>Le paiement n'est considéré comme confirmé qu'après vérification par GANSEKOU.</p>
      </body>
    </html>
    """


@router.get("/cancel", response_class=HTMLResponse)
def paypal_cancel():
    return """
    <!doctype html>
    <html lang="fr">
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>GANSEKOU - Paiement annulé</title>
      <body style="font-family:Arial,sans-serif;text-align:center;padding:40px">
        <h2>Paiement non terminé</h2>
        <p>Vous pouvez revenir dans GANSEKOU et réessayer.</p>
      </body>
    </html>
    """
