import hashlib
import hmac
import re

from dataclasses import asdict
from datetime import datetime, timezone
from uuid import UUID

from fastapi.responses import PlainTextResponse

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
from app.models.marketing_channel import (
    MarketingChannelLead,
    MarketingChannelMessage,
)

from app.models.user import User

from app.schemas.marketing import (
    MarketingActionCreate,
    MarketingActionOut,
    MarketingLeadOut,
    MarketingLeadStatusUpdate,
    MarketingTelegramUpdateOut,
)

from app.services.telegram_marketing_service import (
    redact_bot_token,
    telegram_marketing_service,
)

from app.services.whatsapp_marketing_service import (
    whatsapp_marketing_service,
)

from app.services.marketing_catalog_service import (
    marketing_catalog_service,
)

from app.services.marketing_ai_service import (
    marketing_ai_service,
)

from app.services.marketing_subscription_service import (
    marketing_subscription_service,
)

from app.services import marketing_notification_service as notifications

from app.services.marketing_context_service import (
    ProspectContext,
    build_context,
    normalize,
)

from app.services.marketing_knowledge_service import (
    marketing_knowledge_service,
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

        "campaign_publication_mode": "AUTOMATIC",
        "campaign_human_approval_required": False,
        "multichannel_autopublish_enabled": settings.MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED,

        "whatsapp_cloud_api_configured": bool(
            settings.WHATSAPP_CLOUD_API_ACCESS_TOKEN
            and settings.WHATSAPP_CLOUD_API_PHONE_NUMBER_ID
            and settings.WHATSAPP_CLOUD_API_WABA_ID
        ),

        "whatsapp_webhook_configured": bool(
            settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN
            and settings.WHATSAPP_CLOUD_API_APP_SECRET
        ),

        "whatsapp_enabled": settings.MARKETING_WHATSAPP_ENABLED,

        "marketing_ai_configured": marketing_ai_service.is_configured(),

        "whatsapp_service_configured": whatsapp_marketing_service.is_configured(),

        "meta_page_configured": whatsapp_marketing_service.is_meta_page_configured(),

        "messenger_enabled": settings.MARKETING_MESSENGER_ENABLED,

        "instagram_enabled": settings.MARKETING_INSTAGRAM_ENABLED,

        "facebook_enabled": settings.MARKETING_FACEBOOK_ENABLED,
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

def marketing_requires_human(message: str) -> bool:
    """
    Détecte les sujets qui doivent être examinés par un conseiller.
    Cette détection est volontairement indépendante de l'IA.
    """

    normalized = message.lower().strip()

    sensitive_terms = [
        "remboursement",
        "rembourser",
        "réclamation",
        "reclamation",
        "plainte",
        "problème de paiement",
        "probleme de paiement",
        "paiement effectué",
        "paiement effectue",
        "paiement non reçu",
        "paiement non recu",
        "transaction",
        "débloquer mon compte",
        "debloquer mon compte",
        "mon compte",
        "accès premium",
        "acces premium",
        "abonnement activé",
        "abonnement active",
        "annuler mon abonnement",
        "négocier",
        "negocier",
        "réduction personnalisée",
        "reduction personnalisee",
        "parler à un humain",
        "parler a un humain",
        "conseiller humain",
        "responsable",
        "human support",
        "refund",
        "reimbursement",
        "complaint",
        "payment problem",
        "payment failed",
        "payment not received",
        "transaction",
        "account access",
        "premium access",
        "cancel my subscription",
        "speak to a human",
        "human agent",
        "negotiate",
        # Paiements et transactions
        "paiement a été effectué",
        "paiement a ete effectue",
        "j'ai effectué le paiement",
        "j ai effectue le paiement",
        "j'ai payé mais",
        "j ai paye mais",
        "paiement validé",
        "paiement valide",
        "paiement confirmé",
        "paiement confirme",
        # Problèmes d'activation Premium
        "premium n'est pas activé",
        "premium n'est pas active",
        "premium n'est toujours pas activé",
        "premium n'est toujours pas active",
        "premium pas activé",
        "premium pas active",
        "mon premium ne fonctionne pas",
        "mon premium ne marche pas",
        "abonnement non activé",
        "abonnement non active",
        "abonnement n'est pas activé",
        "abonnement n'est pas active",
        "abonnement pas activé",
        "abonnement pas active",
        "activation premium",
        "problème d'activation",
        "probleme d'activation",
        # Paiement et accès aux contenus
        "j'ai payer",
        "jai payer",
        "j'ai payé",
        "jai payé",
        "j'ai paye",
        "jai paye",
        "j'ai payé l'abonnement",
        "jai payer l'abonnement",
        "abonnement mensuel mais",
        "abonnement annuel mais",
        "je n'ai pas accès",
        "je nai pas accès",
        "je n'ai pas acces",
        "je nai pas acces",
        "pas accès aux contenus",
        "pas acces aux contenus",
        "certains contenus premium",
        "certains contenus",
        "contenus premium non accessibles",
        "contenu premium inaccessible",
        "contenu premium bloqué",
        "contenu premium bloque",
        "accès refusé",
        "acces refuse",
        "premium ne fonctionne pas",
    ]

    return (
        any(term in normalized for term in sensitive_terms)
        or marketing_asks_for_advisor(message)
    )


def marketing_asks_for_advisor(message: str) -> bool:
    """« Je préfère un conseiller », « un conseiller svp »…"""

    normalized = normalize(message)
    advisor = r"(conseill?er|conseillere|advisor|adviser)"

    # « Je ne veux pas de conseiller », « pas besoin d'un conseiller ».
    refusal = (
        r"\b(pas|sans|no|not|don't)\b\s+"
        r"(?:(?:besoin|envie|de|d'|un|une|a|avec|parler|contacter|"
        r"want|need|to|talk|an)\s*){0,4}"
    )

    if re.search(refusal + advisor, normalized):
        return False

    wish = (
        r"(prefere|veux|voudrais|souhaite|aimerais|besoin|parler|contacter|"
        r"joindre|relation|contact|passez|want|need|prefer|talk|speak)"
    )

    return bool(
        re.search(rf"\b{wish}\b[^.!?]{{0,30}}\b{advisor}\b", normalized)
        or re.fullmatch(
            rf"\W*(un |an )?{advisor}\W*(svp|stp|please|s'il vous plait)?\W*",
            normalized,
        )
    )

def load_prospect_context(
    db: Session,
    lead: MarketingLead,
    update: MarketingTelegramUpdate,
    user_message: str,
) -> ProspectContext:
    """
    Reprend le dernier contexte sauvegardé et y ajoute le message.
    Sans sauvegarde (prospects antérieurs) : relecture de l'historique.
    """

    history = db.query(MarketingTelegramUpdate).filter(
        MarketingTelegramUpdate.lead_id == lead.id,
        MarketingTelegramUpdate.id != update.id,
        MarketingTelegramUpdate.update_type == "MESSAGE",
    )
    newest_first = MarketingTelegramUpdate.received_at.desc()
    subject_names = marketing_catalog_service.subject_names(db)

    saved = (
        history.filter(
            MarketingTelegramUpdate.payload.has_key("prospect_context")
        )
        .order_by(newest_first)
        .first()
    )

    if saved:
        context = ProspectContext(**saved.payload["prospect_context"])
    else:
        messages = history.order_by(newest_first).limit(200).all()
        context = build_context(
            [item.message_text for item in reversed(messages)],
            subject_names,
        )

    if not user_message.startswith("/"):
        context.update(user_message, subject_names)

    return context


def build_catalog_reply(
    db: Session,
    context: ProspectContext,
    language: str,
) -> str:
    """Réponse à /catalog, limitée à la classe du prospect si connue."""

    items = (
        marketing_catalog_service.search_for_prospect(
            db=db,
            context=context,
            message="",
            language=language,
            limit=10,
        )
        if context.level or context.subjects
        else marketing_catalog_service.list_catalog(
            db=db,
            language=language,
            limit=10,
        )
    )
    english = language == "en"
    profile = context.summary()

    if not items:
        if profile:
            return (
                f"I found no resource for {profile} in the catalog. "
                "Would you like me to connect you with an advisor to check?"
                if english
                else f"Je ne trouve aucune ressource pour {profile} dans le "
                "catalogue. Souhaitez-vous que je vous mette en relation "
                "avec un conseiller pour vérifier ?"
            )

        return (
            "Le catalogue ne contient actuellement aucun contenu public "
            "à présenter. Vous pouvez nous préciser ce que vous recherchez."
        )

    lines = [
        "📚 Catalogue GANSEKOU" + (f" : {profile}" if profile else ""),
        "",
    ]
    unknown = [
        item for item in items
        if item.get("level_match") == "NIVEAU_NON_RENSEIGNE"
    ]
    known = [item for item in items if item not in unknown]

    def add(item):
        price = item.get("price_xaf")
        lines.append(f"• {item.get('title') or 'Titre non disponible'}")
        lines.append(f"  Type : {item.get('content_type') or 'CONTENU'}")

        if price is not None and price > 0:
            lines.append(f"  Prix : {price} FCFA")

        if item.get("is_premium"):
            lines.append("  Accès : Premium")

        lines.append("")

    for item in known:
        add(item)

    if unknown:
        if not known:
            lines.extend([
                f"Aucune ressource n'est confirmée pour "
                f"{context.level_label}.",
                "",
            ])

        lines.extend([
            "Niveau non renseigné (à vérifier avant de vous y fier) :",
            "",
        ])

        for item in unknown:
            add(item)

    lines.append("Quel contenu souhaitez-vous découvrir ?")

    return "\n".join(lines)


def marketing_accepts_human_handoff(
    message: str,
    previous_assistant_reply: str | None,
) -> bool:
    """
    Reconnaît une acceptation courte uniquement si le dernier
    message du bot proposait explicitement un conseiller.
    """

    if not isinstance(message, str):
        return False

    if not isinstance(previous_assistant_reply, str):
        return False

    normalized_reply = previous_assistant_reply.lower()
    normalized_message = message.lower().strip()

    handoff_phrases = [
        "mettre en relation avec un conseiller",
        "mettre en contact avec un conseiller",
        "contacter un conseiller",
        "transmettre votre demande à un conseiller",
        "transmettre votre demande a un conseiller",
        "parler avec un conseiller",
        "parler à un conseiller",
        "parler a un conseiller",
        "human advisor",
        "speak to an advisor",
        "connect you with an advisor",
    ]

    assistant_offered_handoff = any(
        phrase in normalized_reply
        for phrase in handoff_phrases
    ) or bool(
        # Toute question proposant un conseiller.
        re.search(
            r"(conseiller|advisor)[^.!?]*\?|\b(mette en relation)\b[^?]*\?",
            normalized_reply,
        )
    )

    if not assistant_offered_handoff:
        return False

    affirmative_answers = {
        "oui",
        "ouais",
        "ok",
        "okay",
        "d'accord",
        "d accord",
        "bien sûr",
        "bien sur",
        "volontiers",
        "avec plaisir",
        "je veux",
        "je suis d'accord",
        "je suis d accord",
        "yes",
        "yeah",
        "sure",
        "of course",
        "please",
        "yes please",
        "okay please",
    }

    return normalized_message.strip(" .,!؟") in affirmative_answers

def marketing_has_premium_intent(message: str) -> bool:
    """
    Détecte les demandes d'informations concernant
    les offres et abonnements Premium GANSEKOU.
    """

    normalized = message.lower().strip()

    premium_terms = [
        "premium",
        "abonnement",
        "abonne",
        "abonnée",
        "m'abonner",
        "je veux m'abonner",
        "je souhaite m'abonner",
        "s'abonner",
        "souscrire",
        "souscription",
        "offre premium",
        "offres premium",
        "prix premium",
        "tarif premium",
        "combien coûte",
        "combien coute",
        "combien coûte l'abonnement",
        "abonnement mensuel",
        "abonnement annuel",
        "accès premium",
        "acces premium",
        "premium subscription",
        "subscribe",
        "subscription",
        "subscription price",
        "premium plan",
        "premium plans",
        "monthly subscription",
        "yearly subscription",
    ]

    return any(
        term in normalized
        for term in premium_terms
    )
# ============================================================
# WHATSAPP CLOUD API WEBHOOK
# ============================================================


@router.get(
    "/whatsapp/webhook",
    include_in_schema=False,
)
async def whatsapp_webhook_verification(request: Request):
    """
    Endpoint de vérification initiale du webhook par Meta.
    """

    expected_token = settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN

    if not expected_token:
        raise HTTPException(
            status_code=503,
            detail="Webhook WhatsApp non configuré.",
        )

    mode = request.query_params.get("hub.mode")
    received_token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    if (
        mode == "subscribe"
        and received_token
        and challenge is not None
        and hmac.compare_digest(received_token, expected_token)
    ):
        return PlainTextResponse(content=challenge, status_code=200)

    raise HTTPException(
        status_code=403,
        detail="Vérification du webhook WhatsApp refusée.",
    )


@router.post(
    "/whatsapp/webhook",
    include_in_schema=False,
)
async def whatsapp_webhook_notification(
    request: Request,
    x_hub_signature_256: str | None = Header(
        default=None,
        alias="X-Hub-Signature-256",
    ),
    db: Session = Depends(get_db),
):
    """
    Vérifie la signature Meta, déduplique les événements et traite
    les messages entrants avec l'intelligence commerciale GANSEKOU.
    """

    app_secret = settings.WHATSAPP_CLOUD_API_APP_SECRET

    if not app_secret:
        raise HTTPException(
            status_code=503,
            detail="Secret de l'application Meta non configuré.",
        )

    if not x_hub_signature_256:
        raise HTTPException(
            status_code=403,
            detail="Signature Meta absente.",
        )

    raw_body = await request.body()
    expected_signature = "sha256=" + hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(
        x_hub_signature_256,
        expected_signature,
    ):
        raise HTTPException(
            status_code=403,
            detail="Signature Meta invalide.",
        )

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Notification WhatsApp JSON invalide.",
        ) from exc

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=400,
            detail="Format de notification WhatsApp invalide.",
        )

    try:
        return await whatsapp_marketing_service.process_webhook_payload(
            db=db,
            payload=payload,
        )
    except Exception:
        import logging
        logging.getLogger("uvicorn.error").exception(
            "[GANSEKOU WHATSAPP] Webhook processing failed"
        )
        # Meta reçoit un accusé de réception après validation de la signature.
        # Les messages dont le traitement échoue restent marqués pour reprise
        # lorsqu'un événement identique est livré de nouveau.
        return {
            "ok": True,
            "received": True,
            "processing_error": True,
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

    
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Corps JSON Telegram invalide.",
        ) from exc

    update_id = payload.get("update_id")

    if not isinstance(update_id, int):
        raise HTTPException(
            status_code=400,
            detail="update_id Telegram manquant.",
        )

    # Éviter de traiter deux fois le même événement Telegram.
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

    # Ne pas traiter les groupes comme des conversations commerciales
    # privées. Le bot est destiné aux prospects en conversation directe.
    if chat.get("type") != "private":
        return {
            "ok": True,
            "ignored": "private_chat_only",
        }

    if not isinstance(telegram_user_id, int):
        return {
            "ok": True,
            "ignored": "missing_sender",
        }

    # ------------------------------------------------------------
    # IDENTIFICATION DU PROSPECT
    # ------------------------------------------------------------

    lead = (
        db.query(MarketingLead)
        .filter_by(telegram_user_id=telegram_user_id)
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
            status="NEW",
        )
        db.add(lead)
        db.flush()
    else:
        lead.telegram_chat_id = chat_id
        lead.username = sender.get("username") or lead.username
        lead.first_name = sender.get("first_name") or lead.first_name
        lead.last_name = sender.get("last_name") or lead.last_name
        lead.language_code = (
            sender.get("language_code") or lead.language_code
        )

    lead.last_message_at = datetime.now(timezone.utc)

    # ------------------------------------------------------------
    # ENREGISTREMENT DE L'ÉVÉNEMENT
    # ------------------------------------------------------------

    update = MarketingTelegramUpdate(
        telegram_update_id=update_id,
        telegram_message_id=message.get("message_id"),
        chat_id=chat_id,
        telegram_user_id=telegram_user_id,
        lead=lead,
        message_text=text if isinstance(text, str) else None,
        update_type="MESSAGE" if message else "UNSUPPORTED",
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

    # En mode désactivé, on enregistre les prospects
    # mais on ne déclenche aucune réponse automatique.
    if not settings.MARKETING_TELEGRAM_ENABLED:
        return {
            "ok": True,
            "received": True,
            "stored": True,
            "marketing_disabled": True,
        }

    # Les messages sans texte sont enregistrés, mais ne sont pas
    # transmis au moteur IA dans cette première version.
    if not isinstance(text, str) or not text.strip():
        return {
            "ok": True,
            "received": True,
            "ignored": "non_text_message",
        }

    user_message = text.strip()

    # ------------------------------------------------------------
    # DÉTECTION D'ACCEPTATION D'UN TRANSFERT HUMAIN
    # ------------------------------------------------------------
    
    previous_update = (
        db.query(MarketingTelegramUpdate)
        .filter(
            MarketingTelegramUpdate.lead_id == lead.id,
            MarketingTelegramUpdate.id != update.id,
            MarketingTelegramUpdate.update_type == "MESSAGE",
        )
        .order_by(
            MarketingTelegramUpdate.received_at.desc()
        )
        .first()
    )
    
    previous_assistant_reply = None
    
    if previous_update and isinstance(previous_update.payload, dict):
        previous_assistant_reply = previous_update.payload.get(
            "assistant_reply"
        )
    
    accepted_human_handoff = marketing_accepts_human_handoff(
        message=user_message,
        previous_assistant_reply=previous_assistant_reply,
    )
    
    language = (
        "en"
        if (lead.language_code or "").lower().startswith("en")
        else "fr"
    )

    # ------------------------------------------------------------
    # CONTEXTE DU PROSPECT (reconstruit depuis la base)
    # ------------------------------------------------------------

    context = load_prospect_context(db, lead, update, user_message)

    update.payload = {**update.payload, "prospect_context": asdict(context)}
    db.commit()

    # Notification restée en échec : nouvel essai à ce message.
    if (
        lead.status == "NEEDS_HUMAN"
        and notifications.latest_request(db, lead) is not None
    ):
        await notifications.deliver(db, lead)

    
    # ------------------------------------------------------------
    # COMMANDES TELEGRAM ET TRAITEMENT DES MESSAGES
    # ------------------------------------------------------------

    # Aucun bouton par défaut.
    reply_markup = None

    if user_message.startswith("/start"):

        if language == "en":
            reply = (
                "Welcome to GANSEKOU! 🎓\n\n"
                "I am GANSEKOU's commercial assistant. "
                "I can help you discover our books, courses, "
                "exercises and available exam papers.\n\n"
                "What are you looking for today?"
            )
        else:
            reply = (
                "Bienvenue chez GANSEKOU ! 🎓\n\n"
                "Je suis l'assistant commercial de GANSEKOU. "
                "Je peux vous aider à découvrir nos livres, cours, "
                "exercices et sujets disponibles.\n\n"
                "Que recherchez-vous aujourd'hui ?"
            )

    # ------------------------------------------------------------
    # PREMIUM : COMMANDE OU DEMANDE NATURELLE
    # ------------------------------------------------------------
    
    elif user_message.startswith("/premium"):
    
        lead.status = "INTERESTED_PREMIUM"
        db.commit()
    
        reply = marketing_subscription_service.build_offers_message(
            db=db,
            language=language,
        )
    
        reply_markup = (
            marketing_subscription_service.build_subscription_keyboard(
                language=language,
            )
        )

    # ------------------------------------------------------------
    # CATALOGUE
    # ------------------------------------------------------------

    elif user_message.startswith("/catalog"):

        try:
            reply = build_catalog_reply(db, context, language)

        except Exception:
            reply = (
                "Je rencontre momentanément une difficulté pour "
                "consulter le catalogue GANSEKOU. "
                "Veuillez réessayer dans quelques instants."
            )

    # ------------------------------------------------------------
    # DEMANDES SENSIBLES : TRANSFERT HUMAIN
    # ------------------------------------------------------------

    
    
    elif (
        marketing_requires_human(user_message)
        or accepted_human_handoff
    ):

        
        # Une demande déjà ouverte ou en cours ne doit pas
        # générer une nouvelle notification à chaque message.
        already_waiting = lead.status in {
            "NEEDS_HUMAN",
            "IN_PROGRESS",
        }

        lead.status = (
            "IN_PROGRESS"
            if already_waiting and lead.status == "IN_PROGRESS"
            else "NEEDS_HUMAN"
        )

        request_update = (
            notifications.latest_request(db, lead)
            if already_waiting
            else None
        )

        # Nouvelle demande, ou acceptation explicite alors qu'aucune
        # notification n'a jamais été enregistrée.
        if request_update is None and (
            not already_waiting or accepted_human_handoff
        ):
            profile = context.summary() or "non renseigné"
            admin_message = (
                "🔔 NOUVELLE DEMANDE DE CONSEILLER - GANSEKOU\n\n"
                f"Prospect : {lead.first_name or ''} "
                f"{lead.last_name or ''}\n"
                f"Username : @{lead.username or 'non renseigné'}\n"
                f"Telegram ID : {lead.telegram_user_id}\n"
                f"Chat ID : {lead.telegram_chat_id}\n"
                f"Profil : {profile}\n\n"
                f"Message du prospect : {user_message}\n\n"
                "Statut : NEEDS_HUMAN\n"
                "Action : examiner la demande et contacter le prospect."
            )
            notifications.open_request(update, admin_message)
            request_update = update

        # Statut et notification à envoyer : même transaction.
        db.commit()

        if request_update is None:
            # Demande ancienne, sans preuve d'envoi : ne rien affirmer.
            admin_notification_sent = None
        elif request_update is update:
            admin_notification_sent = await notifications.deliver(db, lead)
        else:
            # Déjà retentée plus haut si elle avait échoué.
            admin_notification_sent = notifications.delivered(request_update)

            if lead.status == "IN_PROGRESS":
                admin_notification_sent = admin_notification_sent or None

        subject = f" ({context.summary()})" if context.summary() else ""

        retrying = (
            admin_notification_sent is False
            and notifications.will_retry(request_update)
        )

        if language == "en":
            if admin_notification_sent:
                reply = (
                    f"Thank you! Your request{subject} has been sent to "
                    "GANSEKOU's team. An advisor can review it."
                )
            elif admin_notification_sent is None:
                reply = (
                    f"Your request{subject} is already recorded for "
                    "GANSEKOU's team."
                )
            else:
                reply = (
                    f"Your request{subject} has been recorded, but I could "
                    "not confirm that our team was notified. "
                    + (
                        "It will be sent again automatically."
                        if retrying
                        else "Please contact GANSEKOU directly."
                    )
                )
        else:
            if admin_notification_sent:
                reply = (
                    f"Merci ! Votre demande{subject} a été transmise à "
                    "l'équipe GANSEKOU. Un conseiller pourra l'examiner."
                )
            elif admin_notification_sent is None:
                reply = (
                    f"Votre demande{subject} est déjà enregistrée pour "
                    "l'équipe GANSEKOU."
                )
            else:
                reply = (
                    f"Votre demande{subject} a été enregistrée, mais je ne "
                    "peux pas confirmer que notre équipe a été notifiée. "
                    + (
                        "Elle sera renvoyée automatiquement."
                        if retrying
                        else "Veuillez contacter directement GANSEKOU."
                    )
                )


    # INTELLIGENCE COMMERCIALE
    # ------------------------------------------------------------

    
    else:

        try:
            catalog_items = marketing_catalog_service.search_for_prospect(
                db=db,
                context=context,
                message=user_message,
                language=language,
                limit=10,
            )

            subscription_plans = marketing_knowledge_service.offers(db)

            # ------------------------------------------------
            # MÉMOIRE CONVERSATIONNELLE DU PROSPECT
            # ------------------------------------------------

            previous_updates = (
                db.query(MarketingTelegramUpdate)
                .filter(
                    MarketingTelegramUpdate.lead_id == lead.id,
                    MarketingTelegramUpdate.id != update.id,
                    MarketingTelegramUpdate.update_type == "MESSAGE",
                )
                .order_by(
                    MarketingTelegramUpdate.received_at.desc()
                )
                .limit(12)
                .all()
            )

            previous_updates.reverse()

            conversation_history = []

            for previous_update in previous_updates:

                previous_text = previous_update.message_text

                if (
                    isinstance(previous_text, str)
                    and previous_text.strip()
                ):
                    conversation_history.append({
                        "role": "user",
                        "content": previous_text.strip(),
                    })

                previous_payload = previous_update.payload or {}

                assistant_reply = previous_payload.get(
                    "assistant_reply"
                )

                assistant_sent = previous_payload.get(
                    "assistant_sent",
                    False,
                )

                if (
                    assistant_sent
                    and isinstance(assistant_reply, str)
                    and assistant_reply.strip()
                ):
                    conversation_history.append({
                        "role": "assistant",
                        "content": assistant_reply.strip(),
                    })

            if not marketing_ai_service.is_configured():
                print(
                    "[GANSEKOU MARKETING] "
                    "IA non configurée : "
                    "vérifier MARKETING_AI_ENABLED "
                    "et MARKETING_AI_API_KEY."
                )

                if language == "en":
                    reply = (
                        "Our AI assistant is temporarily unavailable. "
                        "Please try again shortly or contact our team."
                    )
                else:
                    reply = (
                        "Notre assistant IA est momentanément indisponible. "
                        "Veuillez réessayer dans quelques instants."
                    )

            else:

                reply = await marketing_ai_service.generate_reply(
                    user_message=user_message,
                    catalog_items=catalog_items,
                    language=language,
                    subscription_plans=subscription_plans,
                    conversation_history=conversation_history,
                    prospect_context=context.as_dict(),
                    knowledge=marketing_knowledge_service.build(
                        db, context, language
                    ),
                )
        except Exception as exc:

            print(
                "[GANSEKOU MARKETING] "
                f"Erreur intelligence artificielle : {exc}"
            )

            if language == "en":
                reply = (
                    "I am experiencing a temporary technical issue. "
                    "Please try again shortly."
                )
            else:
                reply = (
                    "Je rencontre momentanément une difficulté technique. "
                    "Veuillez réessayer dans quelques instants."
                )


    
    # ------------------------------------------------------------
    # ENVOI ET ENREGISTREMENT DE LA RÉPONSE TELEGRAM
    # ------------------------------------------------------------

    assistant_sent = False

    try:
        telegram_result = await telegram_marketing_service.send_message(
            chat_id=chat_id,
            text=reply,
            reply_markup=reply_markup,
        )
    
        assistant_sent = bool(telegram_result.get("ok"))
    
        print(
            "[GANSEKOU MARKETING] Réponse envoyée : "
            f"chat_id={chat_id}, "
            f"success={assistant_sent}"
        )
    
    except Exception as exc:
        print(
            "[GANSEKOU MARKETING] Échec envoi Telegram : "
            f"chat_id={chat_id}, "
            f"type={type(exc).__name__}, "
            f"erreur={repr(exc)}"
        )
    
    # ------------------------------------------------------------
    # SAUVEGARDE DE LA RÉPONSE DU BOT POUR LA CONVERSATION
    # ------------------------------------------------------------
    
    try:
        # Relu sous verrou : la file d'attente peut écrire dans ce payload.
        db.refresh(update, with_for_update=True)

        current_payload = (
            update.payload
            if isinstance(update.payload, dict)
            else {}
        )
    
        updated_payload = dict(current_payload)
    
        updated_payload["assistant_reply"] = reply
        updated_payload["assistant_sent"] = assistant_sent
    
        update.payload = updated_payload
    
        db.commit()
    
    except Exception as exc:
        db.rollback()
    
        print(
            "[GANSEKOU MARKETING] "
            "Erreur sauvegarde réponse conversationnelle : "
            f"{repr(exc)}"
        )
    
    return {
        "ok": True,
        "received": True,
        "assistant_sent": assistant_sent,
    }

# ============================================================
# BOITE DE RECEPTION MULTICANALE (WHATSAPP / MESSENGER / INSTAGRAM)
# ============================================================

@router.get("/channels/leads")
def list_marketing_channel_leads(
    channel: str = Query(default="WHATSAPP", pattern="^(WHATSAPP|MESSENGER|INSTAGRAM|FACEBOOK)$"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_marketing_admin(current_user)
    leads = (
        db.query(MarketingChannelLead)
        .filter(MarketingChannelLead.channel == channel)
        .order_by(MarketingChannelLead.last_message_at.desc().nullslast())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": str(lead.id),
            "channel": lead.channel,
            "external_user_id": lead.external_user_id,
            "external_conversation_id": lead.external_conversation_id,
            "display_name": lead.display_name,
            "username": lead.username,
            "language_code": lead.language_code,
            "status": lead.status,
            "last_message_at": lead.last_message_at,
            "created_at": lead.created_at,
        }
        for lead in leads
    ]


@router.get("/channels/leads/{lead_id}/messages")
def get_marketing_channel_messages(
    lead_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_marketing_admin(current_user)
    lead = (
        db.query(MarketingChannelLead)
        .filter(MarketingChannelLead.id == lead_id)
        .first()
    )
    if lead is None:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")

    messages = (
        db.query(MarketingChannelMessage)
        .filter(MarketingChannelMessage.lead_id == lead.id)
        .order_by(MarketingChannelMessage.received_at.asc())
        .limit(500)
        .all()
    )
    return [
        {
            "id": str(message.id),
            "channel": message.channel,
            "provider_message_id": message.provider_message_id,
            "direction": message.direction,
            "message_type": message.message_type,
            "message_text": message.message_text,
            "delivery_status": message.delivery_status,
            "received_at": message.received_at,
        }
        for message in messages
    ]


@router.patch("/channels/leads/{lead_id}/status")
def update_marketing_channel_lead_status(
    lead_id: UUID,
    data: MarketingLeadStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_marketing_admin(current_user)
    lead = (
        db.query(MarketingChannelLead)
        .filter(MarketingChannelLead.id == lead_id)
        .first()
    )
    if lead is None:
        raise HTTPException(status_code=404, detail="Prospect introuvable.")
    lead.status = data.status
    db.commit()
    db.refresh(lead)
    return {
        "id": str(lead.id),
        "channel": lead.channel,
        "external_user_id": lead.external_user_id,
        "display_name": lead.display_name,
        "status": lead.status,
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
# MODIFIER LE STATUT D'UNE DEMANDE HUMAINE
# ============================================================

@router.patch(
    "/leads/{lead_id}/status",
    response_model=MarketingLeadOut,
)
def update_marketing_lead_status(
    lead_id: UUID,
    data: MarketingLeadStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    lead = (
        db.query(MarketingLead)
        .filter(MarketingLead.id == lead_id)
        .first()
    )

    if lead is None:
        raise HTTPException(
            status_code=404,
            detail="Prospect introuvable.",
        )

    if lead.status not in {
        "NEEDS_HUMAN",
        "IN_PROGRESS",
        "RESOLVED",
    }:
        raise HTTPException(
            status_code=409,
            detail="Ce prospect ne possède aucune demande humaine.",
        )

    lead.status = data.status

    db.commit()
    db.refresh(lead)

    return lead


# ============================================================
# HISTORIQUE DES MESSAGES D'UN PROSPECT
# ============================================================

@router.get(
    "/leads/{lead_id}/messages",
    response_model=list[MarketingTelegramUpdateOut],
)
def get_marketing_lead_messages(
    lead_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):

    require_marketing_admin(current_user)

    lead = (
        db.query(MarketingLead)
        .filter(MarketingLead.id == lead_id)
        .first()
    )

    if lead is None:
        raise HTTPException(
            status_code=404,
            detail="Prospect introuvable.",
        )

    messages = (
        db.query(MarketingTelegramUpdate)
        .filter(
            MarketingTelegramUpdate.lead_id == lead.id,
            MarketingTelegramUpdate.update_type == "MESSAGE",
        )
        .order_by(
            MarketingTelegramUpdate.received_at.asc()
        )
        .all()
    )

    return messages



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

        telegram_result = await telegram_marketing_service.send_message(
            action.target_chat_id,
            action.message_text,
        )

        result_data = telegram_result.get("result", {})

        action.status = "SENT"
        action.provider_message_id = result_data.get("message_id")
        action.sent_at = datetime.now(timezone.utc)
        action.error_message = None

    except Exception as exc:

        action.status = "FAILED"

        action.error_message = redact_bot_token(str(exc))[:1000]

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
