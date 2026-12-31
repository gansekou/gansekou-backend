
import re
import httpx

from app.core.config import settings


def format_telegram_text(text: str) -> str:
    """
    Convertit les éléments Markdown et LaTeX courants
    en texte simple lisible dans Telegram.
    """

    if not isinstance(text, str):
        return ""

    result = text

    # Délimiteurs mathématiques LaTeX
    result = re.sub(r"\\\(|\\\)", "", result)
    result = re.sub(r"\\\[|\\\]", "", result)
    result = result.replace("$$", "")
    result = result.replace("$", "")

    # Commandes mathématiques courantes
    replacements = {
        r"\equiv": "≡",
        r"\pmod": "mod",
        r"\mod": "mod",
        r"\times": "×",
        r"\cdot": "·",
        r"\div": "÷",
        r"\leq": "≤",
        r"\geq": "≥",
        r"\neq": "≠",
        r"\in": "∈",
        r"\notin": "∉",
        r"\forall": "∀",
        r"\exists": "∃",
        r"\mathbb{Z}": "ℤ",
        r"\mathbb{N}": "ℕ",
        r"\mathbb{R}": "ℝ",
        r"\infty": "∞",
        r"\sqrt": "√",
        r"\pi": "π",
    }

    for source, target in replacements.items():
        result = result.replace(source, target)

    # Fractions simples : \frac{a}{b} devient (a)/(b)
    result = re.sub(
        r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}",
        r"(\1)/(\2)",
        result,
    )

    # Puissances et indices simples
    result = re.sub(
        r"\^\{([^{}]*)\}",
        r"^(\1)",
        result,
    )
    result = re.sub(
        r"_\{([^{}]*)\}",
        r"_(\1)",
        result,
    )

    # Gras et italique Markdown
    result = re.sub(r"\*\*(.*?)\*\*", r"\1", result, flags=re.DOTALL)
    result = re.sub(r"__(.*?)__", r"\1", result, flags=re.DOTALL)
    result = re.sub(r"(?<!\*)\*(?!\s)(.*?)(?<!\s)\*(?!\*)", r"\1", result)
    result = re.sub(r"(?<!_)_(?!\s)(.*?)(?<!\s)_(?!_)", r"\1", result)

    # Titres Markdown
    result = re.sub(r"^\s{0,3}#{1,6}\s*", "", result, flags=re.MULTILINE)

    # Liens Markdown : [texte](url) devient texte — url
    result = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        r"\1 — \2",
        result,
    )

    # Nettoyage des espaces
    result = re.sub(r"\n{3,}", "\n\n", result)
    result = re.sub(r"[ \t]{2,}", " ", result)

    return result.strip()


class TelegramMarketingService:

    def is_configured(self) -> bool:
        return bool(settings.TELEGRAM_BOT_TOKEN)

    async def register_webhook(
        self,
        webhook_url: str,
        secret_token: str,
    ) -> dict:

        if not self.is_configured():
            raise RuntimeError(
                "Telegram bot token is not configured."
            )

        url = (
            f"https://api.telegram.org/"
            f"bot{settings.TELEGRAM_BOT_TOKEN}/setWebhook"
        )

        payload = {
            "url": webhook_url,
            "secret_token": secret_token,
            "allowed_updates": [
                "message",
                "edited_message",
            ],
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()

            result = response.json()

            if not result.get("ok"):
                raise RuntimeError(
                    f"Telegram webhook error: {result}"
                )

            return result

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        reply_markup: dict | None = None,
    ) -> dict:

        if not self.is_configured():
            raise RuntimeError(
                "Telegram bot token is not configured."
            )

        url = (
            f"https://api.telegram.org/"
            f"bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
        )

        formatted_text = format_telegram_text(text)

        if not formatted_text:
            raise RuntimeError(
                "Impossible d'envoyer un message Telegram vide."
            )

        payload = {
            "chat_id": chat_id,
            "text": formatted_text,
        }

        if reply_markup:
            payload["reply_markup"] = reply_markup

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.post(url, json=payload)
                response.raise_for_status()

                result = response.json()

                if not result.get("ok"):
                    raise RuntimeError(
                        f"Telegram API error: {result}"
                    )

                return result

            except httpx.HTTPStatusError as exc:
                raise RuntimeError(
                    f"Telegram HTTP {exc.response.status_code}: "
                    f"{exc.response.text[:1000]}"
                ) from exc

            except httpx.TimeoutException as exc:
                raise RuntimeError(
                    "Délai dépassé pendant l'envoi du message Telegram."
                ) from exc

            except httpx.RequestError as exc:
                raise RuntimeError(
                    f"Erreur réseau Telegram : {repr(exc)}"
                ) from exc

    async def notify_marketing_admins(
        self,
        text: str,
    ) -> dict:

        raw_chat_ids = (
            settings.MARKETING_ADMIN_TELEGRAM_CHAT_IDS or ""
        )

        chat_ids = [
            value.strip()
            for value in raw_chat_ids.split(",")
            if value.strip()
        ]

        if not chat_ids:
            return {
                "ok": False,
                "reason": "no_admin_chat_ids_configured",
            }

        results = []

        for chat_id in chat_ids:
            try:
                result = await self.send_message(
                    chat_id=chat_id,
                    text=text,
                )

                results.append({
                    "chat_id": chat_id,
                    "sent": True,
                    "result": result,
                })

            except Exception as exc:
                results.append({
                    "chat_id": chat_id,
                    "sent": False,
                    "error": repr(exc),
                })

        return {
            "ok": all(item["sent"] for item in results),
            "results": results,
        }


telegram_marketing_service = TelegramMarketingService()
