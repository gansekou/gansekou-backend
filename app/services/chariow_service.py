from __future__ import annotations

from typing import Any

import httpx

from app.core.config import settings


class ChariowService:

    def __init__(self) -> None:

        self.base_url = settings.CHARIOW_API_BASE_URL.rstrip("/")
        self.api_key = settings.CHARIOW_API_KEY

    async def create_checkout(
        self,
        *,
        product_id: str,
        email: str,
        first_name: str,
        last_name: str,
        phone_number: str,
        custom_metadata: dict[str, str],
    ) -> dict[str, Any]:

        if not self.api_key:
            raise RuntimeError(
                "CHARIOW_API_KEY n'est pas configurée."
            )

        payload = {
            "product_id": product_id,
            "email": email.strip().lower(),
            "first_name": first_name.strip()[:50],
            "last_name": last_name.strip()[:50],
            "phone": {
                "number": phone_number,
                "country_code": "CM",
            },
            "custom_metadata": custom_metadata,
        }

        if settings.CHARIOW_REDIRECT_URL:
            payload["redirect_url"] = settings.CHARIOW_REDIRECT_URL

        async with httpx.AsyncClient(timeout=35.0) as client:

            response = await client.post(
                f"{self.base_url}/checkout",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
            )

        try:
            result = response.json()

        except ValueError as exc:
            raise RuntimeError(
                "Chariow a retourné une réponse non JSON."
            ) from exc

        if response.status_code >= 400:

            message = result.get("message") or "Erreur API Chariow."

            raise RuntimeError(
                f"Chariow HTTP {response.status_code}: {message}"
            )

        data = result.get("data")

        if not isinstance(data, dict):
            raise RuntimeError(
                "Réponse Chariow invalide : objet data absent."
            )

        step = data.get("step")

        if step == "already_purchased":
            return {
                "step": step,
                "data": data,
            }

        if step == "completed":
            return {
                "step": step,
                "data": data,
            }

        payment = data.get("payment") or {}

        checkout_url = payment.get("checkout_url")

        purchase = data.get("purchase") or {}

        if step != "payment" or not checkout_url:
            raise RuntimeError(
                "Chariow n'a pas retourné une URL de paiement valide."
            )

        return {
            "step": step,
            "checkout_url": checkout_url,
            "sale_id": purchase.get("id"),
            "data": data,
        }


chariow_service = ChariowService()
