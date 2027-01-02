
import asyncio
import logging
import re

import httpx

from app.core.config import settings


logger = logging.getLogger("uvicorn.error")

MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (1.0, 2.0)
MAX_RETRY_AFTER_SECONDS = 10
SEND_TIMEOUT = httpx.Timeout(30.0, connect=5.0)

# Erreurs levées avant que la requête ne parte : un nouvel essai
# ne peut pas créer de doublon.
NOT_SENT_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)

_BOT_TOKEN_IN_URL = re.compile(r"/bot[^/\s\"']+")


def redact_bot_token(value: str) -> str:
    return _BOT_TOKEN_IN_URL.sub("/bot<masqué>", value)


class _RedactBotToken(logging.Filter):
    """httpx journalise l'URL complète, qui contient le jeton du bot."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()

        if "/bot" in message:
            record.msg = redact_bot_token(message)
            record.args = None

        return True


logging.getLogger("httpx").addFilter(_RedactBotToken())


class TelegramSendError(RuntimeError):
    """
    delivery_uncertain : la requête est partie et Telegram a peut-être
    livré le message. Le renvoyer automatiquement risque un doublon.
    """

    def __init__(self, message: str, delivery_uncertain: bool = False):
        super().__init__(message)
        self.delivery_uncertain = delivery_uncertain


def _retry_after(response: httpx.Response) -> float:
    try:
        return float(response.json()["parameters"]["retry_after"])
    except (ValueError, KeyError, TypeError):
        return 1.0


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
            try:
                response = await client.post(url, json=payload)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                # "from None" : la cause contient l'URL avec le jeton.
                raise RuntimeError(
                    "Telegram webhook registration failed: "
                    f"{redact_bot_token(str(exc))}"
                ) from None

            result = response.json()

            if not result.get("ok"):
                raise RuntimeError(
                    f"Telegram webhook error: {result}"
                )

            return result

    async def call_api(self, method: str, params: dict | None = None):
        """Appel en lecture de l'API Bot (getMe, getChat…)."""

        if not self.is_configured():
            raise TelegramSendError("Telegram bot token is not configured.")

        url = (
            f"https://api.telegram.org/"
            f"bot{settings.TELEGRAM_BOT_TOKEN}/{method}"
        )

        try:
            async with httpx.AsyncClient(timeout=SEND_TIMEOUT) as client:
                response = await client.post(url, json=params or {})

            result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # "from None" : la cause contient l'URL avec le jeton.
            raise TelegramSendError(
                f"Telegram {method} : {type(exc).__name__}"
            ) from None

        if not result.get("ok"):
            raise TelegramSendError(
                f"Telegram {method} : "
                f"{result.get('description') or response.status_code}"
            )

        return result["result"]

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        reply_markup: dict | None = None,
        format_text: bool = True,
    ) -> dict:

        if not self.is_configured():
            raise RuntimeError(
                "Telegram bot token is not configured."
            )

        url = (
            f"https://api.telegram.org/"
            f"bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
        )

        # Le nettoyage Markdown retire les « _ », y compris dans les liens.
        formatted_text = format_telegram_text(text) if format_text else text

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

        for attempt in range(1, MAX_ATTEMPTS + 1):
            delay = None

            try:
                async with httpx.AsyncClient(timeout=SEND_TIMEOUT) as client:
                    response = await client.post(url, json=payload)

                response.raise_for_status()
                result = response.json()

                if not result.get("ok"):
                    raise TelegramSendError(f"Telegram API error: {result}")

                return result

            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                error = TelegramSendError(
                    f"Telegram HTTP {status_code}: "
                    f"{exc.response.text[:1000]}",
                    delivery_uncertain=status_code >= 500,
                )

                if status_code == 429:
                    wait = _retry_after(exc.response)

                    if wait <= MAX_RETRY_AFTER_SECONDS:
                        delay = max(wait, BACKOFF_SECONDS[0])

            except NOT_SENT_ERRORS as exc:
                error = TelegramSendError(
                    f"Erreur réseau Telegram : {type(exc).__name__}"
                )

                if attempt < MAX_ATTEMPTS:
                    delay = BACKOFF_SECONDS[attempt - 1]

            except (httpx.RequestError, ValueError) as exc:
                error = TelegramSendError(
                    "Livraison Telegram incertaine : "
                    f"{type(exc).__name__}",
                    delivery_uncertain=True,
                )

            logger.warning(
                "[GANSEKOU MARKETING] Envoi Telegram, essai %s/%s échoué : "
                "chat_id=%s, %s",
                attempt, MAX_ATTEMPTS, chat_id, error,
            )

            if delay is None or attempt == MAX_ATTEMPTS:
                raise error from None

            await asyncio.sleep(delay)

    def admin_chat_ids(self) -> list[str]:
        raw_chat_ids = (
            settings.MARKETING_ADMIN_TELEGRAM_CHAT_IDS or ""
        )

        return [
            value.strip()
            for value in raw_chat_ids.split(",")
            if value.strip()
        ]

    async def notify_marketing_admins(
        self,
        text: str,
        chat_ids: list[str] | None = None,
    ) -> dict:

        if chat_ids is None:
            chat_ids = self.admin_chat_ids()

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
                    "uncertain": getattr(exc, "delivery_uncertain", False),
                    "error": redact_bot_token(repr(exc)),
                })

        return {
            "ok": all(item["sent"] for item in results),
            "results": results,
        }


telegram_marketing_service = TelegramMarketingService()
