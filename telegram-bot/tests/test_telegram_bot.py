"""Standalone pytest suite for EV FleetOS Telegram Manager Bot (python-telegram-bot v22.8)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import telegram

BOT_DIR = Path(__file__).resolve().parents[1]
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from bot.alerts_worker import poll_pending_telegram_alerts, send_proactive_alert
from bot.backend_client import BackendClient
from bot.config import BotConfig
from bot.handlers import FleetBotHandlers
from bot.main import build_application


def _fake_update(chat_id: int) -> tuple[SimpleNamespace, AsyncMock]:
    reply_mock = AsyncMock()
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat_id),
        effective_message=SimpleNamespace(reply_text=reply_mock),
    )
    return update, reply_mock


def _mock_backend_transport(state: dict) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Bot-Api-Key") == "test-bot-api-key"
        path = request.url.path

        if path == "/dashboard/summary":
            return httpx.Response(
                200,
                json={
                    "fleet_counts": {
                        "total_vehicles": 10,
                        "available": 6,
                        "on_trip": 2,
                        "charging": 1,
                        "maintenance": 1,
                        "offline_cached": 1,
                        "simulated_count": 9,
                        "device_count": 1,
                    },
                    "delivery_counts": {
                        "total": 15,
                        "pending": 12,
                        "assigned": 0,
                        "in_progress": 2,
                        "completed": 1,
                        "delayed": 0,
                    },
                    "offline_cached_vehicles": [
                        {"reg_number": "KA-01-EV-1006", "driver_name": "Vikram Hegde"}
                    ],
                    "active_alerts": [
                        {
                            "id": 4,
                            "severity": "CRITICAL",
                            "message": "KA-01-EV-1004 at 18% SoC",
                        }
                    ],
                    "latest_optimization": {
                        "id": 2,
                        "optimized": {"total_kwh": 39.4, "cost_inr": 224.29},
                        "delta": {"cost_saved_inr": 115.84},
                    },
                    "data_disclosure": {"simulated_vehicles": 9, "real_device_vehicles": 1},
                },
            )

        if path == "/vehicles":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "reg_number": "KA-01-EV-1001",
                        "model": "Tata Ace EV",
                        "current_soc_pct": 88.0,
                        "status": "ON_TRIP",
                        "data_source": "SIMULATED",
                        "sync_state": "LIVE",
                    },
                    {
                        "id": 6,
                        "reg_number": "KA-01-EV-1006",
                        "model": "Switch IeV3",
                        "current_soc_pct": 54.0,
                        "status": "AVAILABLE",
                        "data_source": "DEVICE",
                        "sync_state": "OFFLINE_CACHED",
                    },
                ],
            )

        if path == "/deliveries":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 14,
                        "order_code": "ORD-2026-014",
                        "status": "IN_PROGRESS",
                        "priority": "URGENT",
                        "assigned_vehicle_id": 1,
                        "pickup_address": "Koramangala Depot",
                        "drop_address": "HSR Layout",
                        "payload_kg": 390.0,
                    },
                    {
                        "id": 1,
                        "order_code": "ORD-2026-001",
                        "status": "PENDING",
                        "priority": "URGENT",
                        "assigned_vehicle_id": None,
                        "pickup_address": "Koramangala",
                        "drop_address": "Indiranagar",
                        "payload_kg": 320.0,
                    },
                ],
            )

        if path == "/stations":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "name": "Koramangala Depot AC Hub",
                        "charger_type": "AC",
                        "available_ports": 7,
                        "total_ports": 8,
                        "max_power_kw": 22.0,
                        "site_grid_cap_kw": 88.0,
                    }
                ],
            )

        if path == "/charging-sessions":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "reg_number": "KA-01-EV-1004",
                        "station_name": "Koramangala Depot AC Hub",
                        "port_no": 1,
                        "start_soc_pct": 18.0,
                        "target_soc_pct": 80.0,
                        "estimated_kw": 3.3,
                        "planned_kwh": 6.8,
                        "start_time": "2026-12-19T18:00:00Z",
                        "end_time": "2026-12-19T20:00:00Z",
                        "charging_strategy": "OFF_PEAK_AC",
                        "status": "ACTIVE",
                    }
                ],
            )

        if path == "/optimize":
            assert request.headers.get("X-Idempotency-Key")
            return httpx.Response(
                200,
                json={
                    "solver_backend": "ORTOOLS_PYWRAPCP",
                    "assignments": [{"delivery_id": 1}],
                    "unserved_deliveries": [],
                    "optimization_run": {
                        "id": 3,
                        "baseline": {
                            "total_kwh": 40.89,
                            "cost_inr": 340.13,
                            "peak_kw": 22.0,
                            "missed_windows": 9,
                            "degradation_score": 25.96,
                        },
                        "optimized": {
                            "total_kwh": 39.42,
                            "cost_inr": 224.29,
                            "peak_kw": 36.0,
                            "missed_windows": 2,
                            "degradation_score": 12.23,
                        },
                        "delta": {
                            "energy_saved_kwh": 1.47,
                            "cost_saved_inr": 115.84,
                        },
                    },
                },
            )

        if path == "/bot/notifications/pending":
            return httpx.Response(200, json=state["pending"])

        if path.startswith("/bot/notifications/") and path.endswith("/ack"):
            nid = int(path.split("/")[3])
            body = json.loads(request.content.decode("utf-8"))
            state["acked"].append({"id": nid, **body})
            state["pending"] = [p for p in state["pending"] if p["id"] != nid]
            return httpx.Response(200, json={"id": nid, **body})

        if path == "/bot/notifications/log":
            body = json.loads(request.content.decode("utf-8"))
            state["logged"].append(body)
            return httpx.Response(200, json={"id": 99, "delivery_status": body["delivery_status"]})

        return httpx.Response(404, json={"detail": "Not found"})

    return httpx.MockTransport(_handler)


def test_ptb_version_and_application_builder() -> None:
    assert telegram.__version__ == "22.8"
    cfg = BotConfig(
        telegram_bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        authorized_chat_ids=frozenset({10001}),
        backend_url="http://127.0.0.1:8000",
        bot_service_api_key="test-bot-api-key",
    )
    app = build_application(cfg)
    assert app is not None
    assert len(app.handlers[0]) >= 8


@pytest.mark.asyncio
async def test_unauthorized_chat_rejected_without_leaking_data() -> None:
    state = {"pending": [], "acked": [], "logged": []}
    client = BackendClient(
        base_url="http://mock-backend",
        bot_api_key="test-bot-api-key",
        transport=_mock_backend_transport(state),
    )
    cfg = BotConfig(
        telegram_bot_token="dummy",
        authorized_chat_ids=frozenset({777777}),
        backend_url="http://mock-backend",
        bot_service_api_key="test-bot-api-key",
    )
    handlers = FleetBotHandlers(cfg, client)

    upd, reply = _fake_update(chat_id=999888777)
    await handlers.fleet(upd, SimpleNamespace())
    reply.assert_awaited_once()
    msg = reply.await_args.args[0]
    assert "Unauthorized" in msg
    assert "999888777" in msg
    assert "Total EVs" not in msg


@pytest.mark.asyncio
async def test_all_eight_commands_and_proactive_alerts() -> None:
    state = {
        "pending": [
            {
                "id": 11,
                "alert_id": 4,
                "message": "Synced 3 offline actions from Driver Arjun — ORD-2026-014 Completed",
            }
        ],
        "acked": [],
        "logged": [],
    }
    client = BackendClient(
        base_url="http://mock-backend",
        bot_api_key="test-bot-api-key",
        transport=_mock_backend_transport(state),
    )
    cfg = BotConfig(
        telegram_bot_token="dummy",
        authorized_chat_ids=frozenset({777777, 888888}),
        backend_url="http://mock-backend",
        bot_service_api_key="test-bot-api-key",
    )
    handlers = FleetBotHandlers(cfg, client)

    u_start, r_start = _fake_update(777777)
    await handlers.start(u_start, SimpleNamespace())
    assert "/report" in r_start.await_args.args[0]

    u_fleet, r_fleet = _fake_update(777777)
    await handlers.fleet(u_fleet, SimpleNamespace())
    assert "Offline Drivers: 1" in r_fleet.await_args.args[0]

    u_veh, r_veh = _fake_update(777777)
    await handlers.vehicles(u_veh, SimpleNamespace())
    assert "[OFFLINE]" in r_veh.await_args.args[0]

    u_del, r_del = _fake_update(777777)
    await handlers.deliveries(u_del, SimpleNamespace())
    assert "ORD-2026-014" in r_del.await_args.args[0]

    u_chg, r_chg = _fake_update(777777)
    await handlers.charging(u_chg, SimpleNamespace())
    assert "Grid Cap 88.0 kW" in r_chg.await_args.args[0]

    u_al, r_al = _fake_update(777777)
    await handlers.alerts(u_al, SimpleNamespace())
    assert "KA-01-EV-1004 at 18% SoC" in r_al.await_args.args[0]

    u_opt, r_opt = _fake_update(777777)
    await handlers.optimize(u_opt, SimpleNamespace())
    assert "Saved INR +115.84" in r_opt.await_args_list[1].args[0]

    u_rep, r_rep = _fake_update(777777)
    await handlers.report(u_rep, SimpleNamespace())
    assert "DAILY EV FLEET REPORT" in r_rep.await_args.args[0]

    # Proactive poller sends queued alerts to all authorized managers and acks DB
    fake_bot = SimpleNamespace(send_message=AsyncMock())
    fake_ctx = SimpleNamespace(
        bot=fake_bot,
        application=SimpleNamespace(bot_data={"config": cfg, "backend_client": client}),
    )
    await poll_pending_telegram_alerts(fake_ctx)
    assert fake_bot.send_message.await_count == 2
    assert len(state["acked"]) == 1
    assert state["acked"][0]["delivery_status"] == "SENT"
    assert state["acked"][0]["recipient"] == "777777,888888"

    # Direct proactive alert helper logs straight into DB notification_logs
    res = await send_proactive_alert(
        bot=fake_bot,
        client=client,
        authorized_chat_ids=cfg.authorized_chat_ids,
        message="Sync conflict on ORD-2026-001 requires review",
    )
    assert res == {"sent": 2, "failed": 0}
    assert len(state["logged"]) == 1
    assert state["logged"][0]["channel"] == "TELEGRAM"
    assert state["logged"][0]["delivery_status"] == "SENT"
