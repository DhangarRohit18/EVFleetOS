"""Tests for JWT auth, CRUD endpoints, RBAC, Swagger docs, and UUIDv4 idempotency."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Delivery, SyncEvent, Vehicle


def _auth_headers(client: TestClient, email: str, password: str = "EvFleet@2026") -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_login_and_swagger_docs(client: TestClient) -> None:
    login_resp = client.post(
        "/auth/login",
        json={"email": "manager@evfleetos.in", "password": "EvFleet@2026"},
    )
    assert login_resp.status_code == 200
    body = login_resp.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"] == "MANAGER"
    assert body["ed25519_key_status"] == "configured"
    pub_resp = client.get("/crypto/public-key")
    assert pub_resp.status_code == 200
    assert body["ed25519_public_key"] == pub_resp.json()["public_key_b64"]

    # Swagger OAuth2 form endpoint
    token_resp = client.post(
        "/auth/token",
        data={"username": "operator@evfleetos.in", "password": "EvFleet@2026"},
    )
    assert token_resp.status_code == 200
    assert "access_token" in token_resp.json()

    # Invalid login rejected
    bad_resp = client.post(
        "/auth/login",
        json={"email": "manager@evfleetos.in", "password": "wrong-password"},
    )
    assert bad_resp.status_code == 401

    # Docs and OpenAPI schema reachable
    assert client.get("/docs").status_code == 200
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    for expected in ("/auth/login", "/auth/extension-manager-session", "/vehicles", "/deliveries", "/stations", "/drivers"):
        assert expected in paths

    # Chrome Extension auto-manager session issues valid MANAGER JWT with zero credentials in client
    ext_sess = client.post("/auth/extension-manager-session")
    assert ext_sess.status_code == 200, ext_sess.text
    assert ext_sess.json()["user"]["role"] == "MANAGER"
    assert ext_sess.json()["access_token"]

    # Chrome MV3 Extension CORS preflight check
    ext_origin = "chrome-extension://abcdefghijklmnopqrstuvwxyzabcdef"
    cors_resp = client.options(
        "/deliveries",
        headers={
            "Origin": ext_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,Content-Type,X-Idempotency-Key",
        },
    )
    assert cors_resp.status_code == 200
    assert cors_resp.headers.get("access-control-allow-origin") == ext_origin


def test_vehicles_crud_and_driver_idempotency(
    client: TestClient, seeded_db: Session
) -> None:
    mgr_headers = _auth_headers(client, "manager@evfleetos.in")
    drv_headers = _auth_headers(client, "arjun.driver@evfleetos.in")

    # List seeded vehicles
    list_resp = client.get("/vehicles", headers=mgr_headers)
    assert list_resp.status_code == 200
    vehicles = list_resp.json()
    assert len(vehicles) == 10

    # Driver cannot register a new vehicle
    new_ev_payload = {
        "reg_number": "KA-01-EV-9999",
        "model": "Tata Ace Pro EV",
        "battery_capacity_kwh": 24.0,
        "current_soc_pct": 85.0,
        "soh_pct": 99.0,
        "base_wh_per_km": 140.0,
        "min_reserve_soc_pct": 15.0,
        "max_payload_kg": 750.0,
        "max_ac_kw": 7.4,
        "max_dc_kw": 30.0,
        "data_source": "SIMULATED",
        "sync_state": "LIVE",
    }
    forbidden_resp = client.post("/vehicles", json=new_ev_payload, headers=drv_headers)
    assert forbidden_resp.status_code == 403

    # Manager creates vehicle with UUIDv4 idempotency_key and retries
    create_key = str(uuid.uuid4())
    create_payload = {**new_ev_payload, "idempotency_key": create_key}
    r1 = client.post("/vehicles", json=create_payload, headers=mgr_headers)
    assert r1.status_code == 201
    assert r1.headers["X-Idempotency-Status"] == "APPLIED"

    r2 = client.post("/vehicles", json=create_payload, headers=mgr_headers)
    assert r2.status_code == 200
    assert r2.headers["X-Idempotency-Status"] == "DUPLICATE_IGNORED"
    assert r2.json()["id"] == r1.json()["id"]

    assert seeded_db.scalar(select(func.count(Vehicle.id))) == 11

    # Driver updates assigned vehicle SoC offline-queued with idempotency_key
    arjun_vehicle = next(v for v in vehicles if v["reg_number"] == "KA-01-EV-1001")
    patch_key = str(uuid.uuid4())
    patch_payload = {
        "current_soc_pct": 79.5,
        "data_source": "DEVICE",
        "sync_state": "OFFLINE_CACHED",
        "was_offline_queued": True,
        "idempotency_key": patch_key,
    }
    p1 = client.patch(
        f"/vehicles/{arjun_vehicle['id']}", json=patch_payload, headers=drv_headers
    )
    assert p1.status_code == 200
    assert p1.headers["X-Idempotency-Status"] == "APPLIED"
    assert p1.json()["current_soc_pct"] == 79.5
    assert p1.json()["data_source"] == "DEVICE"

    p2 = client.patch(
        f"/vehicles/{arjun_vehicle['id']}", json=patch_payload, headers=drv_headers
    )
    assert p2.status_code == 200
    assert p2.headers["X-Idempotency-Status"] == "DUPLICATE_IGNORED"
    assert seeded_db.scalar(
        select(func.count(SyncEvent.id)).where(
            SyncEvent.idempotency_key.in_([create_key, patch_key])
        )
    ) == 2

    # Same idempotency_key with altered payload returns 409 Conflict
    conflict_payload = {**patch_payload, "current_soc_pct": 50.0}
    p_conflict = client.patch(
        f"/vehicles/{arjun_vehicle['id']}", json=conflict_payload, headers=drv_headers
    )
    assert p_conflict.status_code == 409


def test_deliveries_stations_and_drivers_endpoints(
    client: TestClient, seeded_db: Session
) -> None:
    op_headers = _auth_headers(client, "operator@evfleetos.in")
    drv_headers = _auth_headers(client, "arjun.driver@evfleetos.in")

    # Drivers endpoint
    drivers_resp = client.get("/drivers", headers=op_headers)
    assert drivers_resp.status_code == 200
    drivers = drivers_resp.json()
    assert len(drivers) == 5
    arjun = next(d for d in drivers if d["email"] == "arjun.driver@evfleetos.in")
    assert "KA-01-EV-1001" in arjun["assigned_vehicle_regs"]
    assert arjun["active_deliveries_count"] >= 1

    # Stations GET & POST
    stations_resp = client.get("/stations", headers=op_headers)
    assert stations_resp.status_code == 200
    assert len(stations_resp.json()) == 3

    new_station = {
        "name": "HSR Layout Micro-Hub",
        "address": "27th Main, HSR Layout, Bengaluru",
        "lat": 12.9121,
        "lng": 77.6446,
        "total_ports": 4,
        "available_ports": 4,
        "charger_type": "AC",
        "max_power_kw": 11.0,
        "site_grid_cap_kw": 33.0,
        "tariff_schedule_json": {
            "currency": "INR",
            "bands": [{"label": "STANDARD", "start": "00:00", "end": "24:00", "rate_inr_per_kwh": 7.5}],
        },
    }
    st_resp = client.post("/stations", json=new_station, headers=op_headers)
    assert st_resp.status_code == 201
    assert len(client.get("/stations", headers=op_headers).json()) == 4

    # Deliveries GET, POST (idempotent), PATCH by driver
    deliveries_resp = client.get("/deliveries", headers=op_headers)
    assert deliveries_resp.status_code == 200
    assert len(deliveries_resp.json()) == 15

    now = datetime.now(timezone.utc)
    del_key = str(uuid.uuid4())
    new_delivery = {
        "order_code": "ORD-2026-999",
        "pickup_address": "Koramangala Depot",
        "pickup_lat": 12.9352,
        "pickup_lng": 77.6245,
        "drop_address": "Domlur Flyover",
        "drop_lat": 12.9609,
        "drop_lng": 77.6387,
        "distance_km": 4.2,
        "est_duration_min": 15.0,
        "elevation_gain_m": 12.0,
        "payload_kg": 180.0,
        "window_start": (now + timedelta(minutes=20)).isoformat(),
        "window_end": (now + timedelta(minutes=80)).isoformat(),
        "priority": "URGENT",
        "source_channel": "EXTENSION",
    }
    d1 = client.post(
        "/deliveries",
        json=new_delivery,
        headers={**op_headers, "X-Idempotency-Key": del_key},
    )
    assert d1.status_code == 201
    d2 = client.post(
        "/deliveries",
        json=new_delivery,
        headers={**op_headers, "X-Idempotency-Key": del_key},
    )
    assert d2.status_code == 200
    assert d2.headers["X-Idempotency-Status"] == "DUPLICATE_IGNORED"
    assert seeded_db.scalar(select(func.count(Delivery.id))) == 16

    # Driver transitions assigned delivery status
    assigned_del = next(
        d for d in deliveries_resp.json() if d["order_code"] == "ORD-2026-014"
    )
    upd = client.patch(
        f"/deliveries/{assigned_del['id']}",
        json={"status": "COMPLETED", "idempotency_key": str(uuid.uuid4())},
        headers=drv_headers,
    )
    assert upd.status_code == 200
    assert upd.json()["status"] == "COMPLETED"

    # Malformed idempotency_key rejected cleanly (UUIDv4 required)
    bad_key_resp = client.patch(
        f"/deliveries/{assigned_del['id']}",
        json={"status": "DELAYED", "idempotency_key": "not-a-uuidv4"},
        headers=drv_headers,
    )
    assert bad_key_resp.status_code == 422

    # Unassigned driver cannot alter another driver's delivery
    other_drv_headers = _auth_headers(client, "karthik.driver@evfleetos.in")
    cross_drv_resp = client.patch(
        f"/deliveries/{assigned_del['id']}",
        json={"status": "DELAYED"},
        headers=other_drv_headers,
    )
    assert cross_drv_resp.status_code == 403
