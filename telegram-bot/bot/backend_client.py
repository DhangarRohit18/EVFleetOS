"""Thin async REST client integrating Telegram Manager Bot with EV FleetOS /backend."""

from __future__ import annotations

import uuid
from typing import Any, Optional

import httpx


class BackendClient:
    """Calls unified FastAPI endpoints using X-Bot-Api-Key from .env."""

    def __init__(
        self,
        base_url: str,
        bot_api_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.bot_api_key = bot_api_key
        self.transport = transport

    def _headers(self, idempotent: bool = False) -> dict[str, str]:
        hdrs = {
            "X-Bot-Api-Key": self.bot_api_key,
            "Content-Type": "application/json",
        }
        if idempotent:
            hdrs["X-Idempotency-Key"] = str(uuid.uuid4())
        return hdrs

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        idempotent: bool = False,
    ) -> Any:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=15.0,
            transport=self.transport,
        ) as client:
            resp = await client.request(
                method=method,
                url=path,
                params=params,
                json=json_body,
                headers=self._headers(idempotent=idempotent),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_dashboard_summary(self) -> dict[str, Any]:
        return await self._request("GET", "/dashboard/summary")

    async def get_vehicles(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/vehicles")

    async def get_deliveries(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/deliveries")

    async def get_stations(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/stations")

    async def get_charging_sessions(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/charging-sessions")

    async def run_optimize(self, payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        return await self._request(
            "POST", "/optimize", json_body=payload or {}, idempotent=True
        )

    async def get_pending_telegram_notifications(self, limit: int = 25) -> list[dict[str, Any]]:
        return await self._request(
            "GET",
            "/bot/notifications/pending",
            params={"channel": "TELEGRAM", "limit": limit},
        )

    async def ack_notification(
        self,
        notification_id: int,
        delivery_status: str,
        recipient: Optional[str] = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/bot/notifications/{notification_id}/ack",
            json_body={"delivery_status": delivery_status, "recipient": recipient},
        )

    async def log_sent_notification(
        self,
        *,
        recipient: str,
        message: str,
        delivery_status: str = "SENT",
        alert_id: Optional[int] = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/bot/notifications/log",
            json_body={
                "channel": "TELEGRAM",
                "recipient": recipient,
                "message": message,
                "delivery_status": delivery_status,
                "alert_id": alert_id,
            },
        )
