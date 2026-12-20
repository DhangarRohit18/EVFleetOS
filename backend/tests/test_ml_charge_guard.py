"""Tests for trained ML Charge-Delay Guard classifier and automatic DELAY enforcement."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.enums import DeliveryStatus, NotificationChannel
from app.db.models import Alert, Delivery, MlChargeEvaluation, NotificationLog, User, Vehicle


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "EvFleet@2026"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_ml_model_status_retrain_and_predict_endpoints(client: TestClient) -> None:
    mgr_hdr = _auth_headers(client, "manager@evfleetos.in")
    drv_hdr = _auth_headers(client, "arjun.driver@evfleetos.in")

    # Status exposes trained model metrics, feature importances & data transparency
    st = client.get("/ml/charge-guard/status", headers=drv_hdr)
    assert st.status_code == 200, st.text
    st_body = st.json()
    assert st_body["is_estimated"] is True
    assert st_body["metrics"]["accuracy"] >= 0.90
    assert st_body["metrics"]["roc_auc"] >= 0.95
    assert len(st_body["feature_importances"]) == 12

    # Driver cannot retrain; Manager can retrain on live + synthetic data
    assert client.post("/ml/charge-guard/train", json={}, headers=drv_hdr).status_code == 403
    tr = client.post(
        "/ml/charge-guard/train",
        json={"samples": 1200, "seed": 7, "include_db": True},
        headers=mgr_hdr,
    )
    assert tr.status_code == 200, tr.text
    assert tr.json()["dataset"]["total_samples"] == 1200
    assert tr.json()["metrics"]["accuracy"] >= 0.88

    # Low SoC (19%) + long 32 km loaded leg -> AUTO_DELAYED with station suggestion
    low_pred = client.post(
        "/ml/charge-guard/predict",
        json={"vehicle_id": 1, "current_soc_pct": 19.0, "distance_km": 32.0, "payload_kg": 480.0},
        headers=mgr_hdr,
    )
    assert low_pred.status_code == 200, low_pred.text
    low_body = low_pred.json()
    assert low_body["should_delay"] is True
    assert low_body["decision"] == "AUTO_DELAYED"
    assert low_body["delay_probability"] >= 0.50
    assert low_body["recommended_delay_min"] > 0
    assert low_body["recommended_station"] is not None

    # High SoC (90%) + short 5 km light trip -> APPROVED
    ok_pred = client.post(
        "/ml/charge-guard/predict",
        json={"vehicle_id": 1, "current_soc_pct": 90.0, "distance_km": 5.0, "payload_kg": 180.0},
        headers=mgr_hdr,
    )
    assert ok_pred.status_code == 200
    assert ok_pred.json()["should_delay"] is False
    assert ok_pred.json()["decision"] == "APPROVED"


def test_auto_delay_enforced_on_delivery_and_qr_handover(
    client: TestClient, seeded_db: Session
) -> None:
    op_hdr = _auth_headers(client, "operator@evfleetos.in")
    drv_hdr = _auth_headers(client, "karthik.driver@evfleetos.in")
    arjun_hdr = _auth_headers(client, "arjun.driver@evfleetos.in")

    # EV-02 (KA-01-EV-1002) starts at 32% SoC (15% reserve, 21.3 kWh, max 600 kg).
    # A 36 km heavy delivery needs ~6.5+ kWh -> drops below 15% reserve -> must AUTO_DELAY!
    ev2 = seeded_db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1002"))
    karthik = seeded_db.scalar(select(User).where(User.email == "karthik.driver@evfleetos.in"))
    assert ev2 is not None and karthik is not None

    now = datetime.now(timezone.utc)
    create_resp = client.post(
        "/deliveries",
        json={
            "order_code": "ORD-ML-DELAY-1",
            "pickup_address": "Koramangala Depot",
            "pickup_lat": 12.9352,
            "pickup_lng": 77.6245,
            "drop_address": "Whitefield Express",
            "drop_lat": 12.9698,
            "drop_lng": 77.7500,
            "distance_km": 36.0,
            "est_duration_min": 75.0,
            "elevation_gain_m": 120.0,
            "payload_kg": 520.0,
            "window_start": (now + timedelta(minutes=5)).isoformat(),
            "window_end": (now + timedelta(minutes=110)).isoformat(),
            "priority": "URGENT",
            "status": "ASSIGNED",
            "assigned_vehicle_id": ev2.id,
            "assigned_driver_id": karthik.id,
            "source_channel": "DASHBOARD",
            "idempotency_key": str(uuid.uuid4()),
        },
        headers=op_hdr,
    )
    assert create_resp.status_code == 201, create_resp.text
    assert create_resp.headers.get("X-ML-Charge-Guard") == "AUTO_DELAYED"
    created = create_resp.json()
    assert created["status"] == DeliveryStatus.DELAYED.value
    assert created["ml_charge_assessment"]["should_delay"] is True
    assert created["ml_charge_assessment"]["recommended_delay_min"] > 0

    # Driver attempting to start/accept that undercharged trip is auto-held back at DELAYED
    patch_try = client.patch(
        f"/deliveries/{created['id']}",
        json={"status": "IN_PROGRESS", "idempotency_key": str(uuid.uuid4())},
        headers=drv_hdr,
    )
    assert patch_try.status_code == 200, patch_try.text
    assert patch_try.headers.get("X-ML-Charge-Guard") == "AUTO_DELAYED"
    assert patch_try.json()["status"] == DeliveryStatus.DELAYED.value

    # Audit log, Alert, and Telegram/WhatsApp notifications persisted
    assert (
        seeded_db.scalar(
            select(func.count(MlChargeEvaluation.id)).where(
                MlChargeEvaluation.delivery_id == created["id"],
                MlChargeEvaluation.should_delay.is_(True),
            )
        )
        >= 2
    )
    assert seeded_db.scalar(select(Alert).where(Alert.delivery_id == created["id"])) is not None
    assert (
        seeded_db.scalar(
            select(func.count(NotificationLog.id)).where(
                NotificationLog.channel == NotificationChannel.TELEGRAM,
                NotificationLog.message.contains("ML Charge Guard auto-DELAYED"),
            )
        )
        >= 1
    )

    # QR handover guard: drop EV-01 SoC to 18% while ORD-2026-014 is assigned/in-progress -> QR_HANDOVER flags delay!
    ev1 = seeded_db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1001"))
    assert ev1 is not None
    veh1_qr = client.get("/qr/generate/VEH/EV-01", headers=arjun_hdr).json()
    scan_low = client.post(
        "/events/qr-scan",
        json={
            "qr_payload": veh1_qr["payload"],
            "current_soc_pct": 14.0,
            "idempotency_key": str(uuid.uuid4()),
        },
        headers=arjun_hdr,
    )
    assert scan_low.status_code == 200, scan_low.text
    scan_body = scan_low.json()
    assert len(scan_body["ml_charge_warnings"]) >= 1
    assert scan_body["ml_charge_warnings"][0]["should_delay"] is True
    del_14 = seeded_db.scalar(select(Delivery).where(Delivery.order_code == "ORD-2026-014"))
    assert del_14 is not None and del_14.status == DeliveryStatus.DELAYED


def test_evapp_range_predictor_and_telemetry_analytics(client: TestClient) -> None:
    mgr_hdr = _auth_headers(client, "manager@evfleetos.in")

    # 1. Range model status uses genuine held-out scikit-learn metrics on Trip_Telemetry_5000.csv
    st = client.get("/ml/range-status", headers=mgr_hdr)
    assert st.status_code == 200, st.text
    st_body = st.json()
    assert st_body["is_estimated"] is True
    assert st_body["sample_size"] == 5000
    assert st_body["metrics"]["r2"] >= 0.85

    # 2. Depleted EV -> 0 km range and auto-delay triggered when trip > 0 km
    zero_res = client.post(
        "/ml/range-predict",
        json={"battery_percentage": 0, "planned_trip_km": 10.0},
        headers=mgr_hdr,
    )
    assert zero_res.status_code == 200, zero_res.text
    zero_body = zero_res.json()
    assert zero_body["predicted_range_km"] == 0.0
    assert zero_body["battery_status"] == "Depleted"
    assert zero_body["should_delay"] is True

    # 3. Low SoC against long trip -> should_delay=True; high SoC short trip -> should_delay=False
    low_res = client.post(
        "/ml/range-predict",
        json={
            "battery_percentage": 18,
            "battery_capacity_kwh": 30.2,
            "battery_health_percent": 90,
            "planned_trip_km": 95.0,
        },
        headers=mgr_hdr,
    )
    assert low_res.status_code == 200, low_res.text
    assert low_res.json()["should_delay"] is True

    ok_res = client.post(
        "/ml/range-predict",
        json={
            "battery_percentage": 92,
            "battery_capacity_kwh": 40.0,
            "battery_health_percent": 98,
            "planned_trip_km": 15.0,
        },
        headers=mgr_hdr,
    )
    assert ok_res.status_code == 200, ok_res.text
    assert ok_res.json()["should_delay"] is False
    assert ok_res.json()["predicted_range_km"] > 15.0

    # 4. Telemetry analytics cleanly separates live DB records vs Trip_Telemetry_5000 simulated CSV
    ana = client.get("/ml/telemetry-analytics", headers=mgr_hdr)
    assert ana.status_code == 200, ana.text
    ana_body = ana.json()
    assert ana_body["live_fleet"]["total_vehicles"] >= 10
    assert ana_body["dataset_analytics"]["data_source"] == "TRIP_TELEMETRY_5000_CSV_SIMULATED"
    assert ana_body["dataset_analytics"]["is_estimated"] is True
    assert ana_body["dataset_analytics"]["record_count"] == 5000
    assert len(ana_body["dataset_analytics"]["monthly_trends"]) == 12
    assert len(ana_body["dataset_analytics"]["driver_leaderboard"]) >= 5
    assert len(ana_body["dataset_analytics"]["battery_health_sample"]) >= 10
