
import httpx

from app.core.config import settings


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

        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                url,
                json=payload,
            )
            response.raise_for_status()
            return response.json()

    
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

        payload = {
            "chat_id": chat_id,
            "text": text,
        }

        if reply_markup:
            payload["reply_markup"] = reply_markup

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.post(
                    url,
                    json=payload,
                )

                response.raise_for_status()

                result = response.json()

                if not result.get("ok"):
                    raise RuntimeError(
                        f"Telegram API error: {result}"
                    )

                return result

            except httpx.HTTPStatusError as exc:
                raise RuntimeError(
                    "Telegram HTTP error "
                    f"{exc.response.status_code}: "
                    f"{exc.response.text[:1000]}"
                ) from exc

            except httpx.TimeoutException as exc:
                raise RuntimeError(
                    "Telegram request timeout."
                ) from exc

            except httpx.RequestError as exc:
                raise RuntimeError(
                    f"Telegram network error: {str(exc) or repr(exc)}"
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
                    "error": str(exc),
                })

        return {
            "ok": all(item["sent"] for item in results),
            "results": results,
        }



telegram_marketing_service = TelegramMarketingService()
