"""Platform-specific copy adaptation using the verified campaign source."""

import re
from urllib.parse import urlparse

from app.core.config import settings
from app.services.marketing_ai_service import marketing_ai_service
from app.services.marketing_campaign_content import _CLAIMS, _PRICE
from app.services.marketing_subscription_service import marketing_subscription_service
from app.services.marketing_text_format import clean_social_copy


async def adapt_campaign_copy(source: str, channel: str, language: str) -> str:
    normalized = source.lower()
    if any(term in normalized for term in ("premium", "abonnement", "subscription")):
        cta_url = marketing_subscription_service.SUBSCRIPTION_URL
    elif ("livre" in normalized or "book" in normalized or "boutique" in normalized) and settings.BOUTIQUE_URL:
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
    if channel in {"FACEBOOK", "INSTAGRAM"}:
        result = clean_social_copy(result)

    source_prices = {
        re.sub(r"\D", "", match.group(1) or match.group(2))
        for match in _PRICE.finditer(source)
    }
    result_prices = {
        re.sub(r"\D", "", match.group(1) or match.group(2))
        for match in _PRICE.finditer(result)
    }
    if not result_prices.issubset(source_prices):
        raise ValueError(f"Adaptation {channel}: prix absent du texte source.")

    source_claims = {match.group(0).lower() for match in _CLAIMS.finditer(source)}
    result_claims = {match.group(0).lower() for match in _CLAIMS.finditer(result)}
    if not result_claims.issubset(source_claims):
        raise ValueError(f"Adaptation {channel}: affirmation commerciale non vérifiée.")

    allowed_hosts = {urlparse(cta_url).hostname}
    if channel == "TELEGRAM":
        allowed_hosts.update(
            urlparse(url if "://" in url else f"https://{url}").hostname
            for url in re.findall(
                r"(?:https?://|www\.|t\.me/)[^\s]+", source,
            )
        )
    for raw_url in re.findall(
        r"(?:https?://|www\.|t\.me/)[^\s]+|[\w.-]+\.(?:com|cm|shop|net|org)(?:/[^\s]*)?",
        result,
        flags=re.IGNORECASE,
    ):
        candidate = raw_url.rstrip(".,;:!?)]}")
        parsed = urlparse(candidate if "://" in candidate else f"https://{candidate}")
        if parsed.hostname and parsed.hostname.lower() not in {
            host.lower() for host in allowed_hosts if host
        }:
            raise ValueError(f"Adaptation {channel}: lien non autorisé.")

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
