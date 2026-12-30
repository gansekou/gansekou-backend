import httpx

from fastapi import HTTPException

from app.core.config import settings


class TelegramMarketingService:

    API_BASE = "https://api.telegram.org"

    @staticmethod
    def is_configured() -> bool:
        return bool(settings.TELEGRAM_BOT_TOKEN)

    async def register_webhook(
        self,
        webhook_url: str,
        secret_token: str,
    ) -> bool:

        if not settings.TELEGRAM_BOT_TOKEN:
            raise HTTPException(
                status_code=503,
                detail="Bot Telegram non configuré.",
            )

        url = (
            f"{self.API_BASE}/bot"
            f"{settings.TELEGRAM_BOT_TOKEN}/setWebhook"
        )

        try:

            async with httpx.AsyncClient(timeout=15.0) as client:

                response = await client.post(
                    url,
                    json={
                        "url": webhook_url,
                        "secret_token": secret_token,
                        "allowed_updates": [
                            "message",
                            "edited_message",
                        ],
                    },
                )

                response.raise_for_status()

                data = response.json()

        except httpx.HTTPError as exc:

            raise HTTPException(
                status_code=502,
                detail="Impossible d'enregistrer le webhook Telegram.",
            ) from exc

        if not data.get("ok"):

            raise HTTPException(
                status_code=502,
                detail="Telegram a refusé l'enregistrement du webhook.",
            )

        return True

    async def send_message(
        self,
        chat_id: int,
        text: str,
    ) -> int:

        if not settings.TELEGRAM_BOT_TOKEN:

            raise HTTPException(
                status_code=503,
                detail="Bot Telegram non configuré.",
            )

        url = (
            f"{self.API_BASE}/bot"
            f"{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
        )

        try:

            async with httpx.AsyncClient(timeout=15.0) as client:

                response = await client.post(
                    url,
                    json={
                        "chat_id": chat_id,
                        "text": text,
                    },
                )

                response.raise_for_status()

                data = response.json()

        except httpx.HTTPError as exc:

            raise HTTPException(
                status_code=502,
                detail="Impossible de communiquer avec Telegram.",
            ) from exc

        if not data.get("ok"):

            raise HTTPException(
                status_code=502,
                detail="Telegram a refusé le message.",
            )

        return int(data["result"]["message_id"])


telegram_marketing_service = TelegramMarketingService()
