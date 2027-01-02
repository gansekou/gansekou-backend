"""
Génération des publications de campagne à partir du catalogue réel.

L'IA rédige le texte ; les liens sont ajoutés ici, et un texte qui contient
un prix, une remise, une garantie ou un lien absent des données est refusé.
La publication est automatique : ce contrôle remplace une relecture.
"""

import re
from urllib.parse import urlparse
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.content import Content
from app.services.marketing_ai_service import marketing_ai_service
from app.services.marketing_catalog_service import marketing_catalog_service
from app.services.marketing_knowledge_service import (
    ACCESS_RULES,
    marketing_knowledge_service,
)
from app.services.marketing_subscription_service import (
    marketing_subscription_service,
)
from app.services.telegram_marketing_service import format_telegram_text


APP_URL = "https://app.gansekou.com"
MAX_ITEMS = 10

_PRICE = re.compile(
    r"(\d(?:[\d \u00a0\u202f.,]*\d)?)\s*(?:F\s?CFA|FCFA|XAF|francs?\b|F\b)"
    r"|(?:F\s?CFA|FCFA|XAF)\s*(\d(?:[\d \u00a0\u202f.,]*\d)?)",
    re.IGNORECASE,
)
_LINK = re.compile(r"https?://|www\.|t\.me/|\b[\w-]+\.(?:com|cm|shop|net|org)\b",
                   re.IGNORECASE)
_CLAIMS = re.compile(
    r"%|\bpromo\w*|\br[ée]ductions?\b|\bremises?\b|\bsoldes?\b|\bdiscounts?\b"
    r"|\boffre limit[ée]e\b|\bgaranti\w*|\bguarantee\w*"
    r"|\br[ée]ussite assur[ée]e\b",
    re.IGNORECASE,
)


def collect_data(
    db: Session,
    focus: str,
    language: str,
    content_id=None,
    school_class: str | None = None,
) -> dict:
    """Données réelles à promouvoir. 422 s'il n'y a rien à annoncer."""

    items, plans = [], []

    if content_id:
        item = marketing_catalog_service.get_content_by_id(
            db, content_id, language
        )

        if item is None:
            raise HTTPException(
                status_code=404,
                detail="Contenu introuvable dans le catalogue public.",
            )

        items = [item]

    elif focus == "PREMIUM":
        plans = marketing_knowledge_service.offers(db)

    elif school_class:
        items = marketing_catalog_service.list_for_school_class(
            db,
            school_class=school_class,
            language=language,
            limit=MAX_ITEMS,
        )

    else:
        items = marketing_catalog_service.list_catalog(
            db=db,
            language=language,
            content_type=None if focus == "NOUVEAUTES" else focus,
            limit=MAX_ITEMS,
        )
    if not items and not plans:
        raise HTTPException(
            status_code=422,
            detail="Aucun élément du catalogue à promouvoir pour ce choix.",
        )

    content_ids = [UUID(str(item["id"])) for item in items if item.get("id")]
    thumbnails = dict(
        db.query(Content.id, Content.thumbnail_url)
        .filter(Content.id.in_(content_ids))
        .all()
    ) if content_ids else {}

    for item in items:
        if item.get("id"):
            item["thumbnail_url"] = thumbnails.get(UUID(str(item["id"])))
        # Un prix nul n'est pas une offre à annoncer.
        if not item.get("price_xaf"):
            item.pop("price_xaf", None)

        item["description"] = (item.get("description") or "")[:300] or None

        for key in ("id", "chariow_available", "published_at"):
            item.pop(key, None)

    return {
        "catalog": items,
        "subscription_plans": plans,
        "regles_d_acces": ACCESS_RULES,
    }


def check_text(text: str, data: dict) -> None:
    """422 si le texte affirme quelque chose que les données ne disent pas."""

    source = str(data).lower()
    allowed_prices = {
        int(entry["price_xaf"])
        for entry in data["catalog"] + data["subscription_plans"]
        if entry.get("price_xaf")
    }

    problems = [
        f"prix non vérifié « {match.group(0)} »"
        for match in _PRICE.finditer(text)
        if int(re.sub(r"\D", "", match.group(1) or match.group(2)))
        not in allowed_prices
    ]
    problems += [
        f"affirmation non vérifiée « {match.group(0)} »"
        for match in _CLAIMS.finditer(text)
        if match.group(0).lower() not in source
    ]

    if _LINK.search(text):
        problems.append("lien ajouté par l'IA")

    if problems:
        raise HTTPException(
            status_code=422,
            detail=(
                "Texte généré refusé : " + " ; ".join(problems)
                + ". Relancez la génération."
            ),
        )


def build_links(data: dict, language: str) -> str:
    english = language == "en"
    books_only = bool(data["catalog"]) and all(
        item.get("content_type") == "LIVRE" for item in data["catalog"]
    )

    if data["subscription_plans"]:
        label = "Premium plans" if english else "Les formules Premium"
        url = marketing_subscription_service.SUBSCRIPTION_URL
    elif books_only and settings.BOUTIQUE_URL:
        label = "Shop" if english else "La boutique"
        url = settings.BOUTIQUE_URL
    else:
        label = "Discover GANSEKOU" if english else "Découvrir GANSEKOU"
        url = APP_URL

    lines = [f"👉 {label} : {url}"]
    bot = settings.TELEGRAM_BOT_USERNAME.lstrip("@")

    if bot:
        label = "Questions" if english else "Une question"
        lines.append(f"💬 {label} ? https://t.me/{bot}")

    return "\n".join(lines)



def _public_jpeg_url(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return (
        parsed.scheme == "https"
        and parsed.path.lower().endswith((".jpg", ".jpeg"))
    )


async def generate_with_media(
    db: Session,
    focus: str,
    language: str = "fr",
    content_id=None,
    instructions: str | None = None,
    school_class: str | None = None,
    prefer_media: bool = False,
) -> tuple[str, str | None]:
    """Generate verified copy and return its matching public JPEG thumbnail."""
    data = collect_data(
        db, focus, language, content_id, school_class,
    )
    media_item = next(
        (
            item for item in data["catalog"]
            if _public_jpeg_url(item.get("thumbnail_url"))
        ),
        None,
    )
    media_url = media_item.get("thumbnail_url") if media_item else None

    if prefer_media and media_item is not None:
        data["catalog"] = [media_item]

    for item in data["catalog"]:
        item.pop("thumbnail_url", None)

    if not media_url and _public_jpeg_url(settings.MARKETING_INSTAGRAM_DEFAULT_IMAGE_URL):
        media_url = settings.MARKETING_INSTAGRAM_DEFAULT_IMAGE_URL.strip()

    # Ne pas garder de transaction ouverte pendant l'appel à l'IA.
    db.commit()
    generated = format_telegram_text(
        await marketing_ai_service.generate_campaign(data, language, instructions)
    )
    check_text(generated, data)
    return f"{generated}\n\n{build_links(data, language)}", media_url


async def generate(
    db: Session,
    focus: str,
    language: str = "fr",
    content_id=None,
    instructions: str | None = None,
    school_class: str | None = None,
) -> str:
    text, _media_url = await generate_with_media(
        db, focus, language, content_id, instructions, school_class,
    )
    return text
