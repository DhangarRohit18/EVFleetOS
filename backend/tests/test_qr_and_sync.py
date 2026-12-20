"""Phase 3 tests: Ed25519 QR signing, tamper rejection, online scans, offline batch sync, and SMS fallback."""

from __future__ import annotations

import base64
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.crypto import verify_qr_payload
from app.db.enums import (
    AlertSeverity,
    ChargingSessionStatus,
    DeliveryStatus,
    NotificationChannel,
    SyncStatus,
    VehicleStatus,
)
from app.db.models import (
    Alert,
    ChargingSession,
    ChargingStation,
    Delivery,
    NotificationLog,
    SyncEvent,
    User,
    Vehicle,
)


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "EvFleet@2026"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_qr_generation_public_key_and_printable_sheet(client: TestClient) -> None:
    mgr_headers = _auth_headers(client, "manager@evfleetos.in")
    pub_resp = client.get("/crypto/public-key")
    assert pub_resp.status_code == 200
    pub_data = pub_resp.json()
    assert pub_data["algorithm"] == "Ed25519"
    assert len(base64.b64decode(pub_data["public_key_b64"])) == 32
    assert "BEGIN PUBLIC KEY" in pub_data["public_key_pem"]

    # Vehicle QR generation (JSON + PNG)
    veh_qr = client.get("/qr/generate/VEH/EV-01", headers=mgr_headers)
    assert veh_qr.status_code == 200, veh_qr.text
    v_body = veh_qr.json()
    assert v_body["payload"]["type"] == "VEH"
    assert v_body["payload"]["id"] == "EV-01"
    assert v_body["payload"]["reg"] == "KA-01-EV-1001"
    png_bytes = base64.b64decode(v_body["qr_png_base64"])
    assert png_bytes.startswith(b"\x89PNG")

    # Verify offline using only the public key
    verified_v = verify_qr_payload(v_body["payload_json"], public_key_b64=pub_data["public_key_b64"])
    assert verified_v["reg"] == "KA-01-EV-1001"

    # Bay QR generation (raw PNG mode)
    bay_png = client.get("/qr/generate/BAY/CS-DEPOT?port=2&format=png", headers=mgr_headers)
    assert bay_png.status_code == 200
    assert bay_png.headers["content-type"] == "image/png"
    assert bay_png.content.startswith(b"\x89PNG")
    verified_b = verify_qr_payload(bay_png.headers["x-qr-payload"], public_key_b64=pub_data["public_key_b64"])
    assert verified_b["type"] == "BAY"
    assert verified_b["station_id"] == "CS-DEPOT"
    assert verified_b["port"] == 2

    # Printable HTML sheet
    sheet = client.get("/qr/printable-sheet")
    assert sheet.status_code == 200
    assert "KA-01-EV-1001" in sheet.text
    assert "Koramangala Depot AC Hub" in sheet.text
    assert pub_data["public_key_b64"] in sheet.text


def test_tampered_and_expired_qr_rejected_and_rbac_enforced(
    client: TestClient,
) -> None:
    drv_headers = _auth_headers(client, "arjun.driver@evfleetos.in")
    mgr_headers = _auth_headers(client, "manager@evfleetos.in")

    veh_qr = client.get("/qr/generate/VEH/EV-01", headers=drv_headers).json()
    valid_payload = veh_qr["payload"]

    # Manager cannot scan field QRs (only DRIVER or OPERATOR)
    rbac_resp = client.post(
        "/events/qr-scan",
        json={"qr_payload": valid_payload},
        headers=mgr_headers,
    )
    assert rbac_resp.status_code == 403

    # Tampered vehicle payload field (e.g. changing cap_kwh) -> 401
    tampered_field = {**valid_payload, "cap_kwh": 999.0}
    resp_tampered = client.post(
        "/events/qr-scan",
        json={"qr_payload": tampered_field},
        headers=drv_headers,
    )
    assert resp_tampered.status_code == 401

    # Tampered signature bytes -> 401
    bad_sig = "A" + valid_payload["sig"][1:] if valid_payload["sig"][0] != "A" else "B" + valid_payload["sig"][1:]
    tampered_sig = {**valid_payload, "sig": bad_sig}
    resp_bad_sig = client.post(
        "/events/qr-scan",
        json={"qr_payload": tampered_sig},
        headers=drv_headers,
    )
    assert resp_bad_sig.status_code == 401

    # Expired QR (already past exp, even if validly signed? Wait: if exp modified without re-signing -> tampered;
    # Test genuine expired payload signed via helper)
    from app.core.crypto import sign_qr_payload

    expired_dict, _ = sign_qr_payload(
        {
            "type": "VEH",
            "id": "EV-01",
            "reg": "KA-01-EV-1001",
            "cap_kwh": 21.3,
            "wh_km": 145.0,
            "exp": int(time.time()) - 60,
        }
    )
    resp_expired = client.post(
        "/events/qr-scan",
        json={"qr_payload": expired_dict},
        headers=drv_headers,
    )
    assert resp_expired.status_code == 401


def test_online_qr_scan_handover_and_bay_idempotency(
    client: TestClient, seeded_db: Session
) -> None:
    drv_headers = _auth_headers(client, "arjun.driver@evfleetos.in")
    op_headers = _auth_headers(client, "operator@evfleetos.in")

    # 1. Vehicle handover QR scan returns assigned delivery instructions
    veh_qr = client.get("/qr/generate/VEH/EV-01", headers=drv_headers).json()
    handover_key = str(uuid.uuid4())
    scan_1 = client.post(
        "/events/qr-scan",
        json={
            "qr_payload": veh_qr["payload_json"],
            "current_soc_pct": 86.5,
            "idempotency_key": handover_key,
        },
        headers=drv_headers,
    )
    assert scan_1.status_code == 200, scan_1.text
    s1_data = scan_1.json()
    assert s1_data["sync_status"] == "APPLIED"
    assert s1_data["event_type"] == "QR_HANDOVER"
    assert s1_data["vehicle"]["current_soc_pct"] == 86.5
    assert len(s1_data["delivery_instructions"]) >= 1

    # Duplicate retry returns DUPLICATE_IGNORED
    scan_1_dup = client.post(
        "/events/qr-scan",
        json={
            "qr_payload": veh_qr["payload_json"],
            "current_soc_pct": 86.5,
            "idempotency_key": handover_key,
        },
        headers=drv_headers,
    )
    assert scan_1_dup.status_code == 200
    assert scan_1_dup.json()["sync_status"] == "DUPLICATE_IGNORED"

    # 2. Charger bay check-in & check-out with idempotency
    bay_qr = client.get("/qr/generate/BAY/CS-DEPOT?port=2", headers=op_headers).json()
    depot_before = seeded_db.scalar(select(ChargingStation).where(ChargingStation.id == 1))
    assert depot_before is not None
    ports_initial = depot_before.available_ports

    ev2 = seeded_db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1002"))
    assert ev2 is not None

    checkin_key = str(uuid.uuid4())
    in_resp = client.post(
        "/events/qr-scan",
        json={
            "qr_payload": bay_qr["payload"],
            "action": "BAY_CHECKIN",
            "vehicle_id": ev2.id,
            "idempotency_key": checkin_key,
        },
        headers=op_headers,
    )
    assert in_resp.status_code == 200, in_resp.text
    assert in_resp.json()["event_type"] == "BAY_CHECKIN"
    assert in_resp.json()["station"]["available_ports"] == ports_initial - 1
    assert in_resp.json()["charging_instructions"]["port"] == 2

    # Retry check-in -> must NOT decrement available_ports a second time
    in_dup = client.post(
        "/events/qr-scan",
        json={
            "qr_payload": bay_qr["payload"],
            "action": "BAY_CHECKIN",
            "vehicle_id": ev2.id,
            "idempotency_key": checkin_key,
        },
        headers=op_headers,
    )
    assert in_dup.status_code == 200
    assert in_dup.json()["sync_status"] == "DUPLICATE_IGNORED"
    seeded_db.refresh(depot_before)
    assert depot_before.available_ports == ports_initial - 1

    # Bay checkout restores port and marks ChargingSession COMPLETED
    out_resp = client.post(
        "/events/qr-scan",
        json={
            "qr_payload": bay_qr["payload"],
            "action": "BAY_CHECKOUT",
            "vehicle_id": ev2.id,
            "current_soc_pct": 80.0,
            "idempotency_key": str(uuid.uuid4()),
        },
        headers=op_headers,
    )
    assert out_resp.status_code == 200
    assert out_resp.json()["event_type"] == "BAY_CHECKOUT"
    assert out_resp.json()["vehicle"]["status"] == "AVAILABLE"
    assert out_resp.json()["vehicle"]["current_soc_pct"] == 80.0
    assert out_resp.json()["station"]["available_ports"] == ports_initial


def test_out_of_order_offline_batch_sync_duplicates_conflicts_and_tamper(
    client: TestClient, seeded_db: Session
) -> None:
    mgr_headers = _auth_headers(client, "manager@evfleetos.in")
    drv_headers = _auth_headers(client, "arjun.driver@evfleetos.in")

    arjun = seeded_db.scalar(select(User).where(User.email == "arjun.driver@evfleetos.in"))
    karthik = seeded_db.scalar(select(User).where(User.email == "karthik.driver@evfleetos.in"))
    ev1 = seeded_db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1001"))
    del_14 = seeded_db.scalar(select(Delivery).where(Delivery.order_code == "ORD-2026-014"))
    del_01 = seeded_db.scalar(select(Delivery).where(Delivery.order_code == "ORD-2026-001"))
    assert arjun and karthik and ev1 and del_14 and del_01

    # Simulate vehicle going OFFLINE_CACHED while manager reassigns ORD-2026-001 to Karthik
    ev1.sync_state = "OFFLINE_CACHED"
    del_01.assigned_driver_id = karthik.id
    del_01.status = DeliveryStatus.ASSIGNED
    seeded_db.commit()

    veh_qr = client.get("/qr/generate/VEH/EV-01", headers=drv_headers).json()
    base_ts = datetime.now(timezone.utc) - timedelta(minutes=60)

    k_complete = str(uuid.uuid4())
    k_handover = str(uuid.uuid4())
    k_soc_late = str(uuid.uuid4())
    k_inprog = str(uuid.uuid4())
    k_conflict = str(uuid.uuid4())

    # Upload deliberately OUT OF ORDER (10:50 COMPLETED uploaded before 10:25 IN_PROGRESS!)
    scrambled_batch = {
        "events": [
            {
                "idempotency_key": k_complete,
                "event_type": "DELIVERY_STATUS",
                "vehicle_id": ev1.id,
                "delivery_id": del_14.id,
                "payload_json": {"delivery_id": del_14.id, "status": "COMPLETED"},
                "device_timestamp": (base_ts + timedelta(minutes=50)).isoformat(),
            },
            {
                "idempotency_key": k_soc_late,
                "event_type": "SOC_UPDATE",
                "vehicle_id": ev1.id,
                "payload_json": {"current_soc_pct": 68.0},
                "device_timestamp": (base_ts + timedelta(minutes=52)).isoformat(),
            },
            {
                "idempotency_key": k_handover,
                "event_type": "QR_HANDOVER",
                "vehicle_id": ev1.id,
                "payload_json": {"qr_payload": veh_qr["payload"], "current_soc_pct": 85.0},
                "device_timestamp": (base_ts + timedelta(minutes=5)).isoformat(),
            },
            {
                "idempotency_key": k_inprog,
                "event_type": "DELIVERY_STATUS",
                "vehicle_id": ev1.id,
                "delivery_id": del_14.id,
                "payload_json": {"delivery_id": del_14.id, "status": "IN_PROGRESS"},
                "device_timestamp": (base_ts + timedelta(minutes=25)).isoformat(),
            },
            {
                "idempotency_key": k_conflict,
                "event_type": "DELIVERY_STATUS",
                "vehicle_id": ev1.id,
                "delivery_id": del_01.id,
                "payload_json": {"delivery_id": del_01.id, "status": "ACCEPTED"},
                "device_timestamp": (base_ts + timedelta(minutes=30)).isoformat(),
            },
        ]
    }

    sync_resp = client.post("/sync/events", json=scrambled_batch, headers=drv_headers)
    assert sync_resp.status_code == 200, sync_resp.text
    s_body = sync_resp.json()
    assert s_body["processed_count"] == 5
    assert s_body["applied_count"] == 4
    assert s_body["conflict_count"] == 1
    assert s_body["duplicate_ignored_count"] == 0
    assert s_body["notifications_queued"] >= 4

    # Verify chronological final state: COMPLETED (not overwritten backwards by 10:25 IN_PROGRESS!)
    seeded_db.refresh(del_14)
    seeded_db.refresh(del_01)
    seeded_db.refresh(ev1)
    assert del_14.status == DeliveryStatus.COMPLETED
    assert ev1.current_soc_pct == 68.0
    assert ev1.sync_state.value == "LIVE"

    # Manager's reassignment on del_01 must NOT be overwritten; conflict Alert surfaced
    assert del_01.assigned_driver_id == karthik.id
    assert del_01.status == DeliveryStatus.ASSIGNED
    conflict_alerts = seeded_db.scalars(
        select(Alert).where(Alert.delivery_id == del_01.id, Alert.severity == AlertSeverity.WARNING)
    ).all()
    assert len(conflict_alerts) >= 1

    # Verify was_offline_queued=True and bot NotificationLogs created
    synced_ev = seeded_db.scalar(select(SyncEvent).where(SyncEvent.idempotency_key == k_complete))
    assert synced_ev is not None and synced_ev.was_offline_queued is True
    assert seeded_db.scalar(select(func.count(NotificationLog.id)).where(NotificationLog.channel == NotificationChannel.TELEGRAM)) >= 1
    assert seeded_db.scalar(select(func.count(NotificationLog.id)).where(NotificationLog.channel == NotificationChannel.WHATSAPP)) >= 1

    # Re-sending the exact batch -> all 5 return DUPLICATE_IGNORED
    retry_resp = client.post("/sync/events", json=scrambled_batch, headers=drv_headers)
    assert retry_resp.status_code == 200
    r_body = retry_resp.json()
    assert r_body["duplicate_ignored_count"] == 5
    assert r_body["applied_count"] == 0

    # Tampered QR inside offline batch must reject with 401
    tampered_batch = {
        "events": [
            {
                "idempotency_key": str(uuid.uuid4()),
                "event_type": "QR_HANDOVER",
                "vehicle_id": ev1.id,
                "payload_json": {"qr_payload": {**veh_qr["payload"], "reg": "FAKE-999"}},
                "device_timestamp": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }
    bad_sync = client.post("/sync/events", json=tampered_batch, headers=drv_headers)
    assert bad_sync.status_code == 401

    # Dashboard summary shows the surfaced conflict alert cleanly
    summary = client.get("/dashboard/summary", headers=mgr_headers).json()
    assert any("CONFLICT" in a["message"] for a in summary["active_alerts"])


def test_sms_fallback_webhook_parser(client: TestClient, seeded_db: Session) -> None:
    sms_key = str(uuid.uuid4())
    resp = client.post(
        "/webhooks/sms-fallback",
        json={
            "message": "EVF|EV-01|SOC18|ORD-2026-014|DELAY",
            "sender": "+919699080943",
            "idempotency_key": sms_key,
        },
        headers={"X-Bot-Api-Key": "test-bot-api-key"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["severity"] == "CRITICAL"
    assert data["sync_status"] == "APPLIED"
    assert data["parsed"]["soc_pct"] == 18.0
    assert data["notifications_queued"] == 3  # DASHBOARD + TELEGRAM + WHATSAPP

    ev1 = seeded_db.get(Vehicle, 1)
    del14 = seeded_db.scalar(select(Delivery).where(Delivery.order_code == "ORD-2026-014"))
    assert ev1 is not None and ev1.current_soc_pct == 18.0
    assert ev1.sync_state.value == "OFFLINE_CACHED"
    assert del14 is not None and del14.status == DeliveryStatus.DELAYED

    # Duplicate SMS retry returns DUPLICATE_IGNORED
    dup_resp = client.post(
        "/webhooks/sms-fallback",
        json={
            "message": "EVF|EV-01|SOC18|ORD-2026-014|DELAY",
            "sender": "+919699080943",
            "idempotency_key": sms_key,
        },
        headers={"X-Bot-Api-Key": "test-bot-api-key"},
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["sync_status"] == "DUPLICATE_IGNORED"
