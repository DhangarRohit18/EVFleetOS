"""Phase 9 End-to-End Smoke Tests across EV FleetOS APIs, QR signing, offline batch sync, bots & What-If."""

from __future__ import annotations

import base64
import logging
import os
import sys
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Configure isolated test environment BEFORE importing app modules
_E2E_ED25519_PRIV = Ed25519PrivateKey.generate()
_E2E_ED25519_PRIV_B64 = base64.b64encode(
    _E2E_ED25519_PRIV.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
).decode("ascii")

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("AUTO_INIT_DB", "false")
os.environ.setdefault("AUTO_SEED_ON_STARTUP", "false")
os.environ.setdefault("JWT_SECRET_KEY", "e2e-only-jwt-secret-key-at-least-32-chars")
os.environ["ED25519_PRIVATE_KEY_B64"] = _E2E_ED25519_PRIV_B64
os.environ.setdefault("BOT_SERVICE_API_KEY", "e2e-bot-api-key")
os.environ.setdefault("BOT_INTERNAL_SECRET", "e2e-bot-internal-secret")
os.environ["BOT_WEBHOOK_WHATSAPP_URL"] = ""
os.environ["BOT_WEBHOOK_TELEGRAM_URL"] = ""
os.environ.setdefault("SEED_DEFAULT_PASSWORD", "EvFleet@2026")

from app.core.config import get_settings  # noqa: E402
from app.core.crypto import verify_qr_payload  # noqa: E402
from app.db.enums import (  # noqa: E402
    ChargingSessionStatus,
    DeliveryStatus,
    NotificationChannel,
    NotificationStatus,
    SourceChannel,
    SyncStatus,
)
from app.db.init_db import init_db  # noqa: E402
from app.db.models import (  # noqa: E402
    Alert,
    ChargingStation,
    Delivery,
    NotificationLog,
    SyncEvent,
    User,
    Vehicle,
)
from app.db.seed import seed_session  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture()
def e2e_env(tmp_path: Path) -> Generator[tuple[TestClient, Session], None, None]:
    db_file = tmp_path / "e2e_evfleetos.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(test_engine, "connect")
    def _fk_pragma(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

    init_db(test_engine)
    TestingSession = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSession()
    seed_session(session)

    get_settings.cache_clear()
    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield client, session
    app.dependency_overrides.clear()
    session.close()
    test_engine.dispose()


def _login(client: TestClient, email: str) -> dict[str, Any]:
    resp = client.post("/auth/login", json={"email": email, "password": "EvFleet@2026"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_full_hackathon_e2e_flow(
    e2e_env: tuple[TestClient, Session], caplog: pytest.LogCaptureFixture
) -> None:
    client, db = e2e_env
    caplog.set_level(logging.INFO)

    mgr_login = _login(client, "manager@evfleetos.in")
    op_login = _login(client, "operator@evfleetos.in")
    drv_login = _login(client, "arjun.driver@evfleetos.in")

    mgr_hdr = {"Authorization": f"Bearer {mgr_login['access_token']}"}
    op_hdr = {"Authorization": f"Bearer {op_login['access_token']}"}
    drv_hdr = {"Authorization": f"Bearer {drv_login['access_token']}"}
    bot_hdr = {"X-Bot-Api-Key": os.environ["BOT_SERVICE_API_KEY"]}

    # Baseline summary before any mutations
    pre_summary = client.get("/dashboard/summary", headers=mgr_hdr).json()
    assert pre_summary["fleet_counts"]["total_vehicles"] == 10
    assert pre_summary["delivery_counts"]["total"] == 15
    pre_completed = pre_summary["delivery_counts"]["completed"]

    # ------------------------------------------------------------------
    # 1. Chrome Extension creates urgent delivery (source_channel=EXTENSION)
    # ------------------------------------------------------------------
    now = datetime.now(timezone.utc)
    ext_idem_key = str(uuid.uuid4())
    ext_payload = {
        "order_code": "EXT-DEMO-901",
        "pickup_address": "Koramangala Depot",
        "pickup_lat": 12.9352,
        "pickup_lng": 77.6245,
        "drop_address": "Indiranagar 100ft Rd",
        "drop_lat": 12.9784,
        "drop_lng": 77.6408,
        "distance_km": 6.4,
        "est_duration_min": 20.0,
        "elevation_gain_m": 28.0,
        "payload_kg": 310.0,
        "window_start": (now + timedelta(minutes=15)).isoformat(),
        "window_end": (now + timedelta(minutes=75)).isoformat(),
        "priority": "URGENT",
        "source_channel": "EXTENSION",
        "idempotency_key": ext_idem_key,
    }
    ext_resp = client.post("/deliveries", json=ext_payload, headers=op_hdr)
    assert ext_resp.status_code == 201, ext_resp.text
    assert ext_resp.headers["X-Idempotency-Status"] == "APPLIED"
    ext_deliv = ext_resp.json()
    assert ext_deliv["source_channel"] == SourceChannel.EXTENSION.value
    assert ext_deliv["order_code"] == "EXT-DEMO-901"

    # Retrying identical Extension create returns DUPLICATE_IGNORED
    ext_retry = client.post("/deliveries", json=ext_payload, headers=op_hdr)
    assert ext_retry.status_code == 200
    assert ext_retry.headers["X-Idempotency-Status"] == "DUPLICATE_IGNORED"

    # ------------------------------------------------------------------
    # 2. Run POST /optimize -> verify explainable reason + Baseline vs. Optimized delta
    # ------------------------------------------------------------------
    opt_resp = client.post(
        "/optimize",
        json={"urgent_delivery_ids": [ext_deliv["id"]]},
        headers=mgr_hdr,
    )
    assert opt_resp.status_code == 200, opt_resp.text
    opt_data = opt_resp.json()
    assert len(opt_data["assignments"]) >= 1
    assert any(a["delivery_id"] == ext_deliv["id"] for a in opt_data["assignments"])

    ext_assignment = next(a for a in opt_data["assignments"] if a["delivery_id"] == ext_deliv["id"])
    assert "Assigned" in ext_assignment["reason_text"]
    assert len(ext_assignment["reason_text"]) > 20
    assert isinstance(ext_assignment["rejected_alternatives_json"], list)
    assert len(ext_assignment["rejected_alternatives_json"]) >= 1

    delta = opt_data["optimization_run"]["delta"]
    assert delta["is_estimated"] is True
    assert delta["cost_saved_inr"] >= 0
    assert delta["peak_kw_reduced"] >= 0

    # ------------------------------------------------------------------
    # 3. Generate & verify signed Vehicle QR + Charger Bay QR, reject tampered QR
    # ------------------------------------------------------------------
    pub_info = client.get("/crypto/public-key").json()
    assert pub_info["public_key_b64"] == drv_login["ed25519_public_key"]

    veh_qr = client.get("/qr/generate/VEH/EV-01", headers=drv_hdr)
    assert veh_qr.status_code == 200, veh_qr.text
    veh_qr_body = veh_qr.json()
    assert veh_qr_body["payload"]["type"] == "VEH"
    assert veh_qr_body["payload"]["id"] == "EV-01"
    assert verify_qr_payload(veh_qr_body["payload_json"], public_key_b64=pub_info["public_key_b64"])

    bay_qr = client.get("/qr/generate/BAY/CS-DEPOT?port=2", headers=drv_hdr)
    assert bay_qr.status_code == 200, bay_qr.text
    bay_qr_body = bay_qr.json()
    assert bay_qr_body["payload"]["type"] == "BAY"
    assert bay_qr_body["payload"]["station_id"] == "CS-DEPOT"
    assert bay_qr_body["payload"]["port"] == 2
    assert verify_qr_payload(bay_qr_body["payload_json"], public_key_b64=pub_info["public_key_b64"])

    tampered_veh_qr = {**veh_qr_body["payload"], "cap_kwh": 999.0}
    tampered_online = client.post(
        "/events/qr-scan",
        json={"qr_payload": tampered_veh_qr},
        headers=drv_hdr,
    )
    assert tampered_online.status_code == 401

    tampered_offline = client.post(
        "/sync/events",
        json={
            "events": [
                {
                    "idempotency_key": str(uuid.uuid4()),
                    "event_type": "QR_HANDOVER",
                    "vehicle_id": 1,
                    "payload_json": {"qr_payload": tampered_veh_qr},
                    "device_timestamp": now.isoformat(),
                }
            ]
        },
        headers=drv_hdr,
    )
    assert tampered_offline.status_code == 401

    # ------------------------------------------------------------------
    # 4. Offline-queued batch of 3 events (1 duplicate idempotency_key)
    # ------------------------------------------------------------------
    ev1 = db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1001"))
    del_arjun = db.scalar(select(Delivery).where(Delivery.order_code == "ORD-2026-014"))
    assert ev1 is not None and del_arjun is not None

    # Simulate vehicle going OFFLINE_CACHED while Airplane Mode is active
    patch_offline = client.patch(
        f"/vehicles/{ev1.id}",
        json={"sync_state": "OFFLINE_CACHED", "data_source": "DEVICE"},
        headers=op_hdr,
    )
    assert patch_offline.status_code == 200
    assert client.get("/dashboard/summary", headers=mgr_hdr).json()["fleet_counts"]["offline_cached"] == 1

    pre_tg_count = db.scalar(
        select(func.count(NotificationLog.id)).where(NotificationLog.channel == NotificationChannel.TELEGRAM)
    ) or 0
    pre_wa_count = db.scalar(
        select(func.count(NotificationLog.id)).where(NotificationLog.channel == NotificationChannel.WHATSAPP)
    ) or 0

    key_qr = str(uuid.uuid4())
    key_done = str(uuid.uuid4())

    batch_3_events = {
        "events": [
            {
                "idempotency_key": key_qr,
                "event_type": "QR_HANDOVER",
                "vehicle_id": ev1.id,
                "payload_json": {"qr_payload": veh_qr_body["payload"], "current_soc_pct": 83.0},
                "device_timestamp": (now + timedelta(minutes=1)).isoformat(),
            },
            {
                "idempotency_key": key_done,
                "event_type": "DELIVERY_STATUS",
                "vehicle_id": ev1.id,
                "delivery_id": del_arjun.id,
                "payload_json": {"delivery_id": del_arjun.id, "status": "COMPLETED"},
                "device_timestamp": (now + timedelta(minutes=2)).isoformat(),
            },
            # Intentional exact duplicate idempotency_key in the same batch
            {
                "idempotency_key": key_done,
                "event_type": "DELIVERY_STATUS",
                "vehicle_id": ev1.id,
                "delivery_id": del_arjun.id,
                "payload_json": {"delivery_id": del_arjun.id, "status": "COMPLETED"},
                "device_timestamp": (now + timedelta(minutes=3)).isoformat(),
            },
        ]
    }

    sync_resp = client.post("/sync/events", json=batch_3_events, headers=drv_hdr)
    assert sync_resp.status_code == 200, sync_resp.text
    sync_body = sync_resp.json()
    assert sync_body["processed_count"] == 3
    assert sync_body["applied_count"] == 2
    assert sync_body["duplicate_ignored_count"] == 1
    assert sync_body["conflict_count"] == 0
    assert [r["sync_status"] for r in sync_body["results"]] == [
        SyncStatus.APPLIED.value,
        SyncStatus.APPLIED.value,
        SyncStatus.DUPLICATE_IGNORED.value,
    ]
    assert any("DUPLICATE_IGNORED" in rec.message for rec in caplog.records)

    # Confirm DB applied exactly 2 SyncEvents for those keys and flagged was_offline_queued=True
    db_sync_rows = db.scalars(
        select(SyncEvent).where(SyncEvent.idempotency_key.in_([key_qr, key_done]))
    ).all()
    assert len(db_sync_rows) == 2
    assert all(row.was_offline_queued is True for row in db_sync_rows)
    assert all(row.sync_status == SyncStatus.APPLIED for row in db_sync_rows)

    db.refresh(ev1)
    db.refresh(del_arjun)
    assert ev1.sync_state.value == "LIVE"
    assert ev1.data_source.value == "DEVICE"
    assert del_arjun.status == DeliveryStatus.COMPLETED

    # Dashboard KPIs updated dynamically
    post_summary = client.get("/dashboard/summary", headers=mgr_hdr).json()
    assert post_summary["fleet_counts"]["offline_cached"] == 0
    assert post_summary["delivery_counts"]["completed"] == pre_completed + 1

    # Outbound Telegram & WhatsApp NotificationLogs triggered
    post_tg_count = db.scalar(
        select(func.count(NotificationLog.id)).where(NotificationLog.channel == NotificationChannel.TELEGRAM)
    ) or 0
    post_wa_count = db.scalar(
        select(func.count(NotificationLog.id)).where(NotificationLog.channel == NotificationChannel.WHATSAPP)
    ) or 0
    assert post_tg_count > pre_tg_count
    assert post_wa_count > pre_wa_count

    tg_pending = client.get("/bot/notifications/pending?channel=TELEGRAM&limit=50", headers=bot_hdr).json()
    wa_pending = client.get("/bot/notifications/pending?channel=WHATSAPP&limit=50", headers=bot_hdr).json()
    assert any("Synced 2 offline action(s)" in item["message"] for item in tg_pending)
    assert any("Synced 2 offline action(s)" in item["message"] for item in wa_pending)

    # ------------------------------------------------------------------
    # 5. WhatsApp `SOC 22` -> Low SoC warning + off-peak AC vs DC recommendation + Telegram alert
    # ------------------------------------------------------------------
    arjun = db.scalar(select(User).where(User.email == "arjun.driver@evfleetos.in"))
    assert arjun is not None
    soc22_resp = client.patch(
        f"/vehicles/{ev1.id}",
        json={"current_soc_pct": 22.0, "data_source": "DEVICE", "idempotency_key": str(uuid.uuid4())},
        headers={**bot_hdr, "X-Bot-User-Id": str(arjun.id)},
    )
    assert soc22_resp.status_code == 200
    chg_adv = client.post(
        "/bot/charger-request",
        json={"vehicle_id": ev1.id, "idempotency_key": str(uuid.uuid4())},
        headers={**bot_hdr, "X-Bot-User-Id": str(arjun.id)},
    )
    assert chg_adv.status_code == 200
    chg_msg = chg_adv.json()["message"]
    assert "OFF_PEAK_AC" in chg_msg
    assert "Partial DC Top-Up" in chg_msg

    alerts_after_soc = client.get("/dashboard/summary", headers=mgr_hdr).json()["active_alerts"]
    assert any("Low SoC warning" in a["message"] and ev1.reg_number in a["message"] for a in alerts_after_soc)

    # ------------------------------------------------------------------
    # 6. What-If "Disable Charger Station" triggers live re-planning
    # ------------------------------------------------------------------
    depot_stn = db.scalar(select(ChargingStation).order_by(ChargingStation.id.asc()).limit(1))
    assert depot_stn is not None
    whatif_resp = client.post(
        "/optimize",
        json={"disabled_station_ids": [depot_stn.id]},
        headers=mgr_hdr,
    )
    assert whatif_resp.status_code == 200
    whatif_data = whatif_resp.json()
    assert all(cs["station_id"] != depot_stn.id for cs in whatif_data["charging_sessions"])
    assert any("excluded station IDs" in al["message"] for al in whatif_data["alerts_created"])
