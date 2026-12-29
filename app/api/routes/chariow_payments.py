from __future__ import annotations

import hashlib
import hmac
import logging
import re
import uuid

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
)

from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session
from urllib.parse import urlparse

from app.core.config import settings
from app.core.content_access import (
    normalize_content_type,
    require_content_allowed_for_user,
)
from app.core.security import get_current_user
from app.database.session import get_db

from app.models.book_purchase_order import (
    BookEntitlement,
    BookPurchaseOrder,
)

from app.models.chariow_payment_order import ChariowPaymentOrder
from app.models.content import Content
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription

from app.services.chariow_service import chariow_service

from app.services.user_notification_service import (
    create_user_notification,
    dispatch_user_notification,
)


router = APIRouter()
logger = logging.getLogger(__name__)


# ============================================================
# REQUESTS
# ============================================================

class BookCheckoutRequest(BaseModel):
    content_id: uuid.UUID


class SubscriptionCheckoutRequest(BaseModel):
    plan_id: uuid.UUID


# ============================================================
# PHONE
# ============================================================

def _cameroon_phone(value: str | None) -> str | None:

    if not value:
        return None

    digits = re.sub(r"\D", "", value)

    if digits.startswith("00237"):
        digits = digits[5:]

    elif digits.startswith("237"):
        digits = digits[3:]

    elif digits.startswith("0"):
        digits = digits[1:]

    return digits if re.fullmatch(r"6\d{8}", digits) else None


# ============================================================
# CUSTOMER
# ============================================================

def _customer(user: User) -> dict[str, str]:

    data = {
        "email": (user.email or "").strip().lower(),
        "first_name": (user.prenom or "").strip(),
        "last_name": (user.nom or "").strip(),
        "phone_number": _cameroon_phone(user.phone) or "",
    }

    missing = [
        label
        for key, label in (
            ("email", "adresse e-mail"),
            ("first_name", "prénom"),
            ("last_name", "nom"),
            ("phone_number", "numéro camerounais valide"),
        )
        if not data[key]
    ]

    if missing:
        raise HTTPException(
            status_code=400,
            detail=(
                "Complétez votre profil avant le paiement : "
                + ", ".join(missing)
                + "."
            ),
        )

    return data


# ============================================================
# RESPONSE
# ============================================================

def _order_response(
    order: ChariowPaymentOrder,
    duration_days: int | None = None,
) -> dict[str, Any]:

    result = {
        "provider": "CHARIOW",
        "order_id": str(order.id),
        "external_reference": order.external_reference,
        "checkout_url": order.checkout_url,
        "status": order.status,
        "amount_xaf": order.amount_xaf,
        "currency": order.currency,
        "order_type": order.order_type,
    }

    if duration_days is not None:
        result["duration_days"] = duration_days

    return result


# ============================================================
# CREATE CHECKOUT
# ============================================================

async def _new_checkout(
    db: Session,
    user: User,
    *,
    order_type: str,
    product_id: str | None,
    amount_xaf: int,
    content_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
) -> dict[str, Any]:

    if not product_id:
        raise HTTPException(
            503,
            "Identifiant du produit Chariow non configuré.",
        )

    if amount_xaf <= 0:
        raise HTTPException(
            400,
            "Montant de paiement invalide.",
        )

    customer = _customer(user)

    order = ChariowPaymentOrder(
        user_id=user.id,
        content_id=content_id,
        plan_id=plan_id,
        order_type=order_type,
        chariow_product_id=product_id,
        external_reference=(
            f"GAN-{order_type}-{uuid.uuid4().hex[:24].upper()}"
        ),
        amount_xaf=amount_xaf,
        currency="XAF",
        status="PENDING",
    )

    db.add(order)
    db.commit()
    db.refresh(order)

    try:

        result = await chariow_service.create_checkout(
            product_id=product_id,
            email=customer["email"],
            first_name=customer["first_name"],
            last_name=customer["last_name"],
            phone_number=customer["phone_number"],
            custom_metadata={
                "gansekou_order_id": str(order.id),
                "gansekou_user_id": str(user.id),
                "gansekou_type": order_type,
                "gansekou_reference": order.external_reference,
            },
        )

        if result["step"] == "already_purchased":

            order.status = "FAILED"
            order.provider_payload = result["data"]

            db.commit()

            raise HTTPException(
                409,
                (
                    "Chariow indique que ce produit a déjà été acheté. "
                    "Vérifiez le type du produit dans votre boutique."
                ),
            )

        if result["step"] != "payment":

            order.status = "FAILED"
            order.provider_payload = result.get("data")

            db.commit()

            raise HTTPException(
                409,
                "Chariow n'a pas créé une session de paiement payante.",
            )

        order.checkout_url = result["checkout_url"]
        order.chariow_sale_id = result.get("sale_id")
        order.provider_payload = result["data"]

        db.commit()
        db.refresh(order)

        return _order_response(order)

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "ÉCHEC CHECKOUT CHARIOW | order_id=%s | type=%s | product_id=%s",
            order.id,
            order_type,
            product_id,
        )

        db.rollback()

        failed_order = (
            db.query(ChariowPaymentOrder)
            .filter_by(id=order.id)
            .first()
        )

        if failed_order:
            failed_order.status = "FAILED"
            db.commit()

        raise HTTPException(
            502,
            "Impossible de créer le paiement Chariow. Réessayez.",
        ) from exc


# ============================================================
# BUY BOOK
# ============================================================

@router.post("/books", status_code=201)
async def create_book_checkout(
    payload: BookCheckoutRequest,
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
            404,
            "Livre introuvable ou indisponible.",
        )

    if normalize_content_type(book.content_type) != "LIVRE":
        raise HTTPException(
            400,
            "Ce contenu n'est pas un livre.",
        )

    require_content_allowed_for_user(
        db,
        current_user,
        book,
    )

    if book.price_xaf <= 0:
        raise HTTPException(
            400,
            "Ce livre ne nécessite pas d'achat individuel.",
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
            409,
            "Vous possédez déjà ce livre.",
        )

    pending = (
        db.query(ChariowPaymentOrder)
        .filter(
            ChariowPaymentOrder.user_id == current_user.id,
            ChariowPaymentOrder.content_id == book.id,
            ChariowPaymentOrder.order_type == "BOOK",
            ChariowPaymentOrder.status == "PENDING",
            ChariowPaymentOrder.checkout_url.isnot(None),
        )
        .order_by(
            ChariowPaymentOrder.created_at.desc()
        )
        .first()
    )

    if pending:
        return _order_response(pending)

    return await _new_checkout(
        db,
        current_user,
        order_type="BOOK",
        product_id=book.chariow_product_id,
        amount_xaf=book.price_xaf,
        content_id=book.id,
    )


# ============================================================
# PREMIUM SUBSCRIPTION
# ============================================================


@router.post("/subscriptions", status_code=201)
def create_subscription_checkout(
    payload: SubscriptionCheckoutRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Crée une intention de paiement GANSEKOU.
    Le paiement réel est effectué par le widget Chariow Snap.
    """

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

    product_id = (plan.chariow_product_id or "").strip()

    if not product_id:
        raise HTTPException(
            status_code=503,
            detail="Identifiant du produit Chariow non configuré.",
        )

    if not (current_user.email or "").strip():
        raise HTTPException(
            status_code=400,
            detail=(
                "Ajoutez une adresse e-mail à votre profil "
                "GANSEKOU avant le paiement."
            ),
        )

    # --------------------------------------------------------
    # URL centrale de la boutique Chariow
    # --------------------------------------------------------

    boutique_url = (settings.BOUTIQUE_URL or "").strip().rstrip("/")

    if not boutique_url:
        raise HTTPException(
            status_code=503,
            detail="L'adresse de la boutique Chariow n'est pas configurée.",
        )

    if not boutique_url.startswith(("https://", "http://")):
        boutique_url = f"https://{boutique_url}"

    parsed_url = urlparse(boutique_url)

    if (
        not parsed_url.netloc
        or parsed_url.path not in ("", "/")
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise HTTPException(
            status_code=503,
            detail="L'adresse BOUTIQUE_URL est invalide.",
        )

    checkout_url = f"{boutique_url}/{product_id}"

    # --------------------------------------------------------
    # Recherche d'une commande en attente
    # --------------------------------------------------------

    pending = (
        db.query(ChariowPaymentOrder)
        .filter(
            ChariowPaymentOrder.user_id == current_user.id,
            ChariowPaymentOrder.plan_id == plan.id,
            ChariowPaymentOrder.order_type == "SUBSCRIPTION",
            ChariowPaymentOrder.status == "PENDING",
            ChariowPaymentOrder.chariow_product_id == product_id,
            ChariowPaymentOrder.amount_xaf == plan.price_xaf,
        )
        .order_by(
            ChariowPaymentOrder.created_at.desc()
        )
        .first()
    )

    if not pending:
        pending = ChariowPaymentOrder(
            user_id=current_user.id,
            plan_id=plan.id,
            order_type="SUBSCRIPTION",
            chariow_product_id=product_id,
            external_reference=(
                f"GAN-SNAP-SUB-{uuid.uuid4().hex[:24].upper()}"
            ),
            amount_xaf=plan.price_xaf,
            currency="XAF",
            status="PENDING",
            checkout_url=checkout_url,
        )

        db.add(pending)

    else:
        # Actualise le lien si le domaine de la boutique change.
        pending.checkout_url = checkout_url

    db.commit()
    db.refresh(pending)

    return {
        "provider": "CHARIOW",
        "checkout_mode": "SNAP",
        "order_id": str(pending.id),
        "external_reference": pending.external_reference,
        "checkout_url": checkout_url,
        "snap_product_id": product_id,
        "status": pending.status,
        "amount_xaf": pending.amount_xaf,
        "currency": pending.currency,
        "order_type": "SUBSCRIPTION",
        "duration_days": plan.duration_days,
    }



# ============================================================
# CHECK ORDER STATUS
# ============================================================

@router.get("/orders/{order_id}")
def get_order_status(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    order = (
        db.query(ChariowPaymentOrder)
        .filter(
            ChariowPaymentOrder.id == order_id,
            ChariowPaymentOrder.user_id == current_user.id,
        )
        .first()
    )

    if not order:
        raise HTTPException(
            404,
            "Commande introuvable.",
        )

    return {
        "order_id": str(order.id),
        "order_type": order.order_type,
        "status": order.status,
        "amount_xaf": order.amount_xaf,
        "currency": order.currency,
        "content_id": (
            str(order.content_id)
            if order.content_id else None
        ),
        "plan_id": (
            str(order.plan_id)
            if order.plan_id else None
        ),
        "paid_at": order.paid_at,
    }


# ============================================================
# VERIFY CHARIOW PULSE SIGNATURE
# ============================================================

def _valid_pulse_signature(
    raw: bytes,
    received: str,
) -> bool:

    secret = settings.CHARIOW_PULSE_SECRET

    if not secret or not received.startswith("sha256="):
        return False

    expected = "sha256=" + hmac.new(
        secret.encode(),
        raw,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(
        expected,
        received,
    )


# ============================================================
# GRANT BOOK ACCESS
# ============================================================

def _grant_book_access(
    db: Session,
    order: ChariowPaymentOrder,
    sale_id: str,
) -> None:

    book_order = BookPurchaseOrder(
        user_id=order.user_id,
        content_id=order.content_id,
        amount_xaf=order.amount_xaf,
        currency="XAF",
        payment_method="CHARIOW",
        provider="CHARIOW",
        status="PAID",
        external_reference=(
            f"CHARIOW-{order.external_reference}"
        ),
        provider_reference=sale_id,
        paid_at=order.paid_at,
    )

    db.add(book_order)
    db.flush()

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

        if entitlement.revoked_at is None:
            return

        entitlement.revoked_at = None
        entitlement.order_id = book_order.id
        entitlement.granted_at = datetime.now(timezone.utc)

    else:

        db.add(
            BookEntitlement(
                user_id=order.user_id,
                content_id=order.content_id,
                order_id=book_order.id,
            )
        )


# ============================================================
# ACTIVATE PREMIUM
# ============================================================

def _activate_subscription(
    db: Session,
    order: ChariowPaymentOrder,
) -> None:

    plan = (
        db.query(SubscriptionPlan)
        .filter(
            SubscriptionPlan.id == order.plan_id
        )
        .first()
    )

    if not plan:
        raise ValueError(
            "Formule Premium associée à la commande introuvable."
        )

    active = (
        db.query(UserSubscription)
        .filter(
            UserSubscription.user_id == order.user_id,
            UserSubscription.status == "ACTIVE",
        )
        .with_for_update()
        .all()
    )

    now = datetime.now(timezone.utc)

    for subscription in active:
        subscription.status = "EXPIRED"

    db.add(
        UserSubscription(
            user_id=order.user_id,
            plan_id=plan.id,
            status="ACTIVE",
            starts_at=now,
            expires_at=now + timedelta(
                days=plan.duration_days
            ),
            auto_renew=False,
        )
    )


# ============================================================
# CHARIOW WEBHOOK
# ============================================================

@router.post("/webhook")
async def chariow_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):

    raw = await request.body()

    if not _valid_pulse_signature(
        raw,
        request.headers.get(
            "x-chariow-signature",
            "",
        ),
    ):
        raise HTTPException(
            401,
            "Signature Chariow invalide.",
        )

    delivery_id = request.headers.get(
        "x-pulse-delivery-id"
    )

    event = request.headers.get(
        "x-pulse-event"
    )

    if not delivery_id or not event:
        raise HTTPException(
            400,
            "En-têtes Pulse incomplets.",
        )

    try:
        payload = await request.json()

    except Exception as exc:
        raise HTTPException(
            400,
            "JSON Pulse invalide.",
        ) from exc

    if not isinstance(payload, dict) or payload.get("event") != event:
        raise HTTPException(
            400,
            "Événement Pulse incohérent.",
        )

    sale = payload.get("sale") or {}

    # Une même vente peut déclencher plusieurs livraisons Pulse (ou un replay).
    # L'identifiant de vente évite de réutiliser une autre intention PENDING.
    sale_id_for_dedupe = sale.get("id")
    if sale_id_for_dedupe:
        already_recorded_sale = (
            db.query(ChariowPaymentOrder)
            .filter(
                ChariowPaymentOrder.chariow_sale_id == str(sale_id_for_dedupe)
            )
            .first()
        )
        if already_recorded_sale and already_recorded_sale.status == "PAID":
            return {
                "received": True,
                "already_processed": True,
            }

    metadata = sale.get("custom_metadata") or {}

    raw_order_id = metadata.get("gansekou_order_id")
    is_snap_order = False

    if raw_order_id:
        # Ancien parcours API Checkout : la commande est identifiée par ses
        # métadonnées GANSEKOU transmises à Chariow.
        try:
            order_id = uuid.UUID(str(raw_order_id))
        except ValueError as exc:
            raise HTTPException(
                400,
                "Référence de commande GANSEKOU invalide.",
            ) from exc

        order = (
            db.query(ChariowPaymentOrder)
            .filter(ChariowPaymentOrder.id == order_id)
            .with_for_update()
            .first()
        )

        if not order:
            raise HTTPException(
                404,
                "Commande GANSEKOU introuvable.",
            )

        if (
            metadata.get("gansekou_user_id") != str(order.user_id)
            or metadata.get("gansekou_type") != order.order_type
            or metadata.get("gansekou_reference") != order.external_reference
        ):
            raise HTTPException(
                409,
                "Métadonnées de commande incohérentes.",
            )
    else:
        # Snap ne transmet pas l'identifiant de commande GANSEKOU. On ne
        # rapproche donc une vente que si elle correspond à une intention
        # PENDING créée par un utilisateur connecté, avec son e-mail exact,
        # le produit Premium et le montant configuré dans notre Backend.
        if event != "successful.sale":
            return {"received": True, "ignored": True}

        product = payload.get("product") or {}
        customer = payload.get("customer") or {}
        product_id = product.get("id")
        customer_email = (customer.get("email") or "").strip().lower()

        if not product_id or not customer_email:
            logger.warning(
                "Pulse Snap ignoré : product.id ou customer.email absent. delivery=%s",
                delivery_id,
            )
            return {"received": True, "ignored": True}

        plan = (
            db.query(SubscriptionPlan)
            .filter(
                SubscriptionPlan.chariow_product_id == product_id,
                SubscriptionPlan.is_active.is_(True),
                SubscriptionPlan.is_premium.is_(True),
            )
            .first()
        )

        if not plan:
            logger.warning(
                "Pulse Snap ignoré : produit Premium inconnu. product_id=%s",
                product_id,
            )
            return {"received": True, "ignored": True}

        matched_users = (
            db.query(User)
            .filter(func.lower(User.email) == customer_email)
            .limit(2)
            .all()
        )

        if len(matched_users) != 1:
            logger.warning(
                "Pulse Snap ignoré : compte GANSEKOU absent ou e-mail ambigu. product_id=%s",
                product_id,
            )
            return {"received": True, "ignored": True}

        matched_user = matched_users[0]

        order = (
            db.query(ChariowPaymentOrder)
            .filter(
                ChariowPaymentOrder.user_id == matched_user.id,
                ChariowPaymentOrder.plan_id == plan.id,
                ChariowPaymentOrder.order_type == "SUBSCRIPTION",
                ChariowPaymentOrder.chariow_product_id == product_id,
                ChariowPaymentOrder.amount_xaf == plan.price_xaf,
                ChariowPaymentOrder.currency == "XAF",
                ChariowPaymentOrder.status == "PENDING",
            )
            .order_by(ChariowPaymentOrder.created_at.desc())
            .with_for_update()
            .first()
        )

        if not order:
            logger.warning(
                "Pulse Snap sans intention de paiement correspondante. email=%s product_id=%s delivery=%s",
                customer_email,
                product_id,
                delivery_id,
            )
            return {"received": True, "ignored": True}

        is_snap_order = True

    if order.pulse_delivery_id == delivery_id:
        return {
            "received": True,
            "duplicate": True,
        }

    if order.status == "PAID":
        return {
            "received": True,
            "already_paid": True,
        }

    # --------------------------------------------------------
    # SUCCESSFUL SALE
    # --------------------------------------------------------

    if event == "successful.sale":

        product = payload.get("product") or {}

        if product.get("id") != order.chariow_product_id:
            raise HTTPException(
                409,
                "Produit Chariow différent de la commande.",
            )

        if is_snap_order:
            customer = payload.get("customer") or {}
            customer_email = (customer.get("email") or "").strip().lower()
            matched_user_email = (
                db.query(User.email)
                .filter(User.id == order.user_id)
                .scalar()
                or ""
            ).strip().lower()

            if not customer_email or customer_email != matched_user_email:
                raise HTTPException(
                    409,
                    "L'adresse e-mail du paiement ne correspond pas au compte GANSEKOU.",
                )

        sale_amount = sale.get("amount") or {}

        try:
            received_amount = Decimal(
                str(sale_amount.get("value"))
            )

        except (InvalidOperation, TypeError):
            raise HTTPException(
                400,
                "Montant de vente Chariow invalide.",
            )

        if (
            sale_amount.get("currency") != "XAF"
            or received_amount != Decimal(order.amount_xaf)
        ):
            raise HTTPException(
                409,
                "Devise ou montant différent de la commande GANSEKOU.",
            )

        if sale.get("status") != "completed":
            raise HTTPException(
                409,
                "La vente Chariow n'est pas finalisée.",
            )

        sale_id = sale.get("id")

        if not sale_id:
            raise HTTPException(
                400,
                "Identifiant de vente Chariow absent.",
            )

        order.status = "PAID"
        order.chariow_sale_id = str(sale_id)
        order.pulse_delivery_id = delivery_id
        order.provider_payload = payload
        order.paid_at = datetime.now(timezone.utc)

        try:

            if order.order_type == "BOOK":

                _grant_book_access(
                    db,
                    order,
                    str(sale_id),
                )

                title = "Achat de livre confirmé"

                message = (
                    "Votre paiement Chariow est confirmé. "
                    "Votre livre est maintenant accessible dans GANSEKOU."
                )

                notification_type = "BOOK_PURCHASE_CONFIRMED"

                notification_data = {
                    "order_id": str(order.id),
                    "content_id": str(order.content_id),
                    "provider": "CHARIOW",
                    "status": "PAID",
                    "permanent_access": True,
                }

            else:

                _activate_subscription(
                    db,
                    order,
                )

                title = "Abonnement Premium activé"

                message = (
                    "Votre paiement Chariow est confirmé. "
                    "Votre abonnement Premium GANSEKOU est maintenant actif."
                )

                notification_type = "SUBSCRIPTION_ACTIVATED"

                notification_data = {
                    "order_id": str(order.id),
                    "plan_id": str(order.plan_id),
                    "provider": "CHARIOW",
                    "status": "PAID",
                }

            notification = create_user_notification(
                db,
                user_id=order.user_id,
                title=title,
                message=message,
                type_=notification_type,
                data=notification_data,
            )

            db.commit()

        except Exception:
            db.rollback()
            raise

        dispatch_user_notification(
            background_tasks,
            notification,
        )

        return {
            "received": True,
            "status": "PAID",
        }

    # --------------------------------------------------------
    # ABANDONED / FAILED
    # --------------------------------------------------------

    if event == "abandoned.sale":

        order.status = "CANCELLED"

    elif event == "failed.sale":

        order.status = "FAILED"

    else:

        return {
            "received": True,
            "ignored": True,
            "event": event,
        }

    order.pulse_delivery_id = delivery_id
    order.provider_payload = payload

    db.commit()

    return {
        "received": True,
        "status": order.status,
    }
