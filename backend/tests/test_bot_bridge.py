"""Backend tests for Phase 7 Bot Bridge endpoints and proactive alert triggers."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.enums import NotificationChannel, NotificationStatus
from app.db.models import NotificationLog, Vehicle


def test_bot_api_key_access_and_notification_lifecycle(
    client: TestClient, seeded_db: Session
) -> None:
    bot_headers = {"X-Bot-Api-Key": "test-bot-api-key"}

    # Bot can read summary and trigger optimize without user password
    sum_resp = client.get("/dashboard/summary", headers=bot_headers)
    assert sum_resp.status_code == 200
    assert sum_resp.json()["fleet_counts"]["total_vehicles"] == 10

    opt_resp = client.post("/optimize", json={}, headers=bot_headers)
    assert opt_resp.status_code == 200

    # Unauthorized bot key rejected on /bot/*
    assert client.get("/bot/notifications/pending?channel=TELEGRAM").status_code == 401

    # Resolve driver by phone and telegram chat id
    res_user = client.get(
        "/bot/users/resolve",
        params={"phone": "9699080943"},
        headers=bot_headers,
    )
    assert res_user.status_code == 200
    assert res_user.json()["email"] == "arjun.driver@evfleetos.in"

    # Trigger low SoC proactive alert via vehicle PATCH
    mgr_login = client.post(
        "/auth/login",
        json={"email": "manager@evfleetos.in", "password": "EvFleet@2026"},
    ).json()
    mgr_hdr = {"Authorization": f"Bearer {mgr_login['access_token']}"}
    ev1 = seeded_db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1001"))
    assert ev1 is not None

    patch_low = client.patch(
        f"/vehicles/{ev1.id}",
        json={"current_soc_pct": 16.5, "idempotency_key": str(uuid.uuid4())},
        headers=mgr_hdr,
    )
    assert patch_low.status_code == 200

    # Pending Telegram notification contains low battery alert
    pending_tg = client.get(
        "/bot/notifications/pending",
        params={"channel": "TELEGRAM"},
        headers=bot_headers,
    )
    assert pending_tg.status_code == 200
    items = pending_tg.json()
    low_item = next(i for i in items if "Low battery alert" in i["message"])

    # Acknowledge delivery as SENT
    ack = client.post(
        f"/bot/notifications/{low_item['id']}/ack",
        json={"delivery_status": "SENT", "recipient": "5551234"},
        headers=bot_headers,
    )
    assert ack.status_code == 200
    db_row = seeded_db.get(NotificationLog, low_item["id"])
    assert db_row is not None
    assert db_row.delivery_status == NotificationStatus.SENT
    assert db_row.recipient == "5551234"
    assert db_row.channel == NotificationChannel.TELEGRAM

    # Verify optimizer queued driver ASSIGNMENT / CHARGING_REMINDER for WHATSAPP
    wa_pending = client.get(
        "/bot/notifications/pending",
        params={"channel": "WHATSAPP", "limit": 50},
        headers=bot_headers,
    )
    assert wa_pending.status_code == 200
    assert len(wa_pending.json()) >= 1


def test_whatsapp_lid_normalization_delegated_rbac_and_charger_request(
    client: TestClient, seeded_db: Session
) -> None:
    bot_headers = {"X-Bot-Api-Key": "test-bot-api-key"}

    # Device suffix :4 on @s.whatsapp.net normalizes to Arjun's canonical account
    dev_jid_resp = client.get(
        "/bot/users/resolve",
        params={"whatsapp_jid": "919699080943:4@s.whatsapp.net"},
        headers=bot_headers,
    )
    assert dev_jid_resp.status_code == 200
    arjun = dev_jid_resp.json()
    assert arjun["email"] == "arjun.driver@evfleetos.in"
    assert arjun["canonical_whatsapp_jid"] == "919699080943@s.whatsapp.net"

    # Unbound @lid fails until linked via /bot/whatsapp/bind-lid
    lid = "24819204810291@lid"
    assert (
        client.get("/bot/users/resolve", params={"whatsapp_lid": lid}, headers=bot_headers).status_code
        == 404
    )
    bind_resp = client.post(
        "/bot/whatsapp/bind-lid",
        json={"lid_jid": lid, "pn_jid": "919699080943@s.whatsapp.net"},
        headers=bot_headers,
    )
    assert bind_resp.status_code == 200
    assert bind_resp.json()["user_id"] == arjun["id"]

    # Subsequent lookup via @lid or @s.whatsapp.net resolves to the exact same user
    lid_resolved = client.get(
        "/bot/users/resolve",
        params={"whatsapp_jid": f"24819204810291:1@lid"},
        headers=bot_headers,
    )
    assert lid_resolved.status_code == 200
    assert lid_resolved.json()["id"] == arjun["id"]

    # Delegated driver action via X-Bot-User-Id enforces strict driver RBAC + UUIDv4 idempotency
    vehicles = client.get("/vehicles", headers=bot_headers).json()
    ev1 = next(v for v in vehicles if v["assigned_driver_id"] == arjun["id"])
    ev2 = next(v for v in vehicles if v["assigned_driver_id"] != arjun["id"] and v["assigned_driver_id"] is not None)

    forbidden = client.patch(
        f"/vehicles/{ev2['id']}",
        json={"current_soc_pct": 50.0, "idempotency_key": str(uuid.uuid4())},
        headers={**bot_headers, "X-Bot-User-Id": str(arjun["id"])},
    )
    assert forbidden.status_code == 403

    soc_key = str(uuid.uuid4())
    arjun_bot_headers = {**bot_headers, "X-Bot-User-Id": str(arjun["id"]), "X-Idempotency-Key": soc_key}
    ok1 = client.patch(f"/vehicles/{ev1['id']}", json={"current_soc_pct": 42.0}, headers=arjun_bot_headers)
    assert ok1.status_code == 200
    assert ok1.headers["X-Idempotency-Status"] == "APPLIED"
    ok2 = client.patch(f"/vehicles/{ev1['id']}", json={"current_soc_pct": 42.0}, headers=arjun_bot_headers)
    assert ok2.status_code == 200
    assert ok2.headers["X-Idempotency-Status"] == "DUPLICATE_IGNORED"

    # Charger request endpoint uses backend scoring and UUIDv4 idempotency
    chg_key = str(uuid.uuid4())
    chg1 = client.post(
        "/bot/charger-request",
        json={"idempotency_key": chg_key},
        headers={**bot_headers, "X-Bot-User-Id": str(arjun["id"])},
    )
    assert chg1.status_code == 200
    assert chg1.headers["X-Idempotency-Status"] == "APPLIED"
    assert chg1.json()["vehicle_reg"] == ev1["reg_number"]
    assert "Bay #" in chg1.json()["message"]

    chg2 = client.post(
        "/bot/charger-request",
        json={"idempotency_key": chg_key},
        headers={**bot_headers, "X-Bot-User-Id": str(arjun["id"])},
    )
    assert chg2.status_code == 200
    assert chg2.headers["X-Idempotency-Status"] == "DUPLICATE_IGNORED"

    # Manager JWT can query /bot/whatsapp/status proxy (driver forbidden)
    drv_login = client.post(
        "/auth/login",
        json={"email": "arjun.driver@evfleetos.in", "password": "EvFleet@2026"},
    ).json()
    assert (
        client.get(
            "/bot/whatsapp/status",
            headers={"Authorization": f"Bearer {drv_login['access_token']}"},
        ).status_code
        == 403
    )
    mgr_login = client.post(
        "/auth/login",
        json={"email": "manager@evfleetos.in", "password": "EvFleet@2026"},
    ).json()
    wa_proxy = client.get(
        "/bot/whatsapp/status",
        headers={"Authorization": f"Bearer {mgr_login['access_token']}"},
    )
    assert wa_proxy.status_code == 200
    assert wa_proxy.json()["status"] in {"OFFLINE", "DISCONNECTED", "QR_READY", "CONNECTED"}
