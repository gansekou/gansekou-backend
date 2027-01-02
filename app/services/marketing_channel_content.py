"""Platform-specific copy adaptation using the verified campaign source."""

from app.core.config import settings
from app.services.marketing_ai_service import marketing_ai_service
from app.services.marketing_subscription_service import marketing_subscription_service


async def adapt_campaign_copy(source: str, channel: str, language: str) -> str:
    normalized = source.lower()
    if any(term in normalized for term in ("premium", "abonnement", "subscription")):
        cta_url = marketing_subscription_service.SUBSCRIPTION_URL
    elif "livre" in normalized or "book" in normalized or "boutique" in normalized:
        cta_url = settings.BOUTIQUE_URL
    else:
        cta_url = "https://app.gansekou.com"

    result = await marketing_ai_service.adapt_campaign(
        source_content=source,
        channel=channel,
        language=language,
        cta_url=cta_url,
    )
    result = result.strip()
    limit = {
        "TELEGRAM": 4096,
        "FACEBOOK": 8000,
        "INSTAGRAM": 2200,
        "WHATSAPP": 1024,
    }[channel]
    if not result or len(result) > limit:
        raise ValueError(
            f"Le texte adapté à {channel} est vide ou dépasse {limit} caractères."
        )
    return result
