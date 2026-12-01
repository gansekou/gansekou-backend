
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import httpx

from app.core.config import settings


class PayPalService:
    def __init__(self):
        self.base_url = settings.PAYPAL_BASE_URL.rstrip("/")
        self.client_id = settings.PAYPAL_CLIENT_ID
        self.client_secret = settings.PAYPAL_CLIENT_SECRET

    @staticmethod
    def xaf_to_eur(amount_xaf: int) -> str:
        if amount_xaf <= 0:
            raise ValueError("Le montant doit être positif.")

        rate = Decimal(str(settings.PAYPAL_XAF_PER_EUR))
        if rate <= 0:
            raise ValueError("Taux de conversion PayPal invalide.")

        amount = (
            Decimal(amount_xaf) / rate
        ).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )

        if amount <= Decimal("0.00"):
            raise ValueError("Montant inférieur au minimum PayPal.")

        return format(amount, ".2f")

    async def _access_token(self) -> str:
        if not self.client_id or not self.client_secret:
            raise RuntimeError("Identifiants PayPal non configurés.")

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{self.base_url}/v1/oauth2/token",
                auth=(self.client_id, self.client_secret),
                data={"grant_type": "client_credentials"},
                headers={"Accept": "application/json"},
            )

        response.raise_for_status()
        data = response.json()

        token = data.get("access_token")
        if not token:
            raise RuntimeError("PayPal n'a pas retourné de jeton.")

        return token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        token = await self._access_token()

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        if request_id:
            headers["PayPal-Request-Id"] = request_id[:108]

        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.request(
                method,
                f"{self.base_url}{path}",
                json=payload,
                headers=headers,
            )

        try:
            data = response.json()
        except Exception:
            data = {"raw_response": response.text}

        if response.status_code >= 400:
            raise RuntimeError(
                f"Erreur PayPal HTTP {response.status_code}: {data}"
            )

        return data

    async def create_order(
        self,
        *,
        amount_eur: str,
        reference: str,
        description: str,
        request_id: str,
    ) -> dict[str, Any]:
        payload = {
            "intent": "CAPTURE",
            "purchase_units": [
                {
                    "reference_id": reference,
                    "custom_id": reference,
                    "invoice_id": reference,
                    "description": description[:127],
                    "amount": {
                        "currency_code": settings.PAYPAL_CURRENCY,
                        "value": amount_eur,
                    },
                }
            ],
            "application_context": {
                "brand_name": "GANSEKOU",
                "user_action": "PAY_NOW",
                "return_url": settings.PAYPAL_RETURN_URL,
                "cancel_url": settings.PAYPAL_CANCEL_URL,
                "shipping_preference": "NO_SHIPPING",
            },
        }

        return await self._request(
            "POST",
            "/v2/checkout/orders",
            payload=payload,
            request_id=request_id,
        )

    async def get_order(self, order_id: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/v2/checkout/orders/{order_id}",
        )

    async def capture_order(
        self,
        order_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v2/checkout/orders/{order_id}/capture",
            payload={},
            request_id=request_id,
        )

    @staticmethod
    def approval_url(order: dict) -> str | None:
        for link in order.get("links", []):
            if link.get("rel") in ("approve", "payer-action"):
                return link.get("href")
        return None


paypal_service = PayPalService()
