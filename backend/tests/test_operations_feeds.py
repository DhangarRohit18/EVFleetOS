"""Tests for Phase 4 dashboard feed endpoints: sessions, sync audit log, notifications, alert ack."""

from fastapi.testclient import TestClient


def _auth_headers(client: TestClient, email: str = "manager@evfleetos.in") -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "EvFleet@2026"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_dashboard_operation_feeds_and_alert_ack(client: TestClient) -> None:
    mgr_headers = _auth_headers(client, "manager@evfleetos.in")

    # Run optimize so charging sessions and alerts exist
    opt = client.post("/optimize", json={}, headers=mgr_headers)
    assert opt.status_code == 200

    sess_resp = client.get("/charging-sessions", headers=mgr_headers)
    assert sess_resp.status_code == 200
    assert len(sess_resp.json()) >= 1
    assert "station_name" in sess_resp.json()[0]
    assert "estimated_kw" in sess_resp.json()[0]

    sync_resp = client.get("/sync/events", headers=mgr_headers)
    assert sync_resp.status_code == 200
    assert isinstance(sync_resp.json(), list)

    notif_resp = client.get("/notifications", headers=mgr_headers)
    assert notif_resp.status_code == 200
    assert len(notif_resp.json()) >= 1

    summary = client.get("/dashboard/summary", headers=mgr_headers).json()
    assert len(summary["active_alerts"]) >= 1
    first_alert_id = summary["active_alerts"][0]["id"]

    ack = client.post(f"/alerts/{first_alert_id}/acknowledge", headers=mgr_headers)
    assert ack.status_code == 200
    assert ack.json()["is_acknowledged"] is True

    # Verify websocket endpoint enforces token and streams tick
    with client.websocket_connect(
        f"/ws/fleet?token={mgr_headers['Authorization'].split(' ', 1)[1]}"
    ) as ws:
        tick = ws.receive_json()
        assert tick["type"] == "fleet_tick"


def test_seeded_ui_coverage_nearby_and_gps_ping(client: TestClient) -> None:
    mgr_headers = _auth_headers(client, "manager@evfleetos.in")
    drv_headers = _auth_headers(client, "arjun.driver@evfleetos.in")

    # Verify all UI tables are pre-populated on clean seed before user actions
    summary = client.get("/dashboard/summary", headers=mgr_headers).json()
    assert summary["latest_optimization"] is not None
    assert summary["latest_optimization"]["delta"]["cost_saved_inr"] > 0
    assert len(summary["latest_assignments"]) >= 3

    sessions = client.get("/charging-sessions", headers=mgr_headers).json()
    assert len(sessions) >= 4
    sync_events = client.get("/sync/events", headers=mgr_headers).json()
    assert len(sync_events) >= 3
    notifs = client.get("/notifications", headers=mgr_headers).json()
    channels = {n["channel"] for n in notifs}
    assert {"DASHBOARD", "WHATSAPP", "TELEGRAM"}.issubset(channels)
    ml_st = client.get("/ml/charge-guard/status", headers=mgr_headers).json()
    assert len(ml_st["recent_evaluations"]) >= 2

    # Driver pushes real-time GPS ping -> backend stores coordinates & marks DEVICE
    ping = client.post(
        "/vehicles/telemetry-ping",
        json={"lat": 12.9716, "lng": 77.6412, "current_soc_pct": 85.0},
        headers=drv_headers,
    )
    assert ping.status_code == 200, ping.text
    ping_body = ping.json()
    assert ping_body["last_lat"] == 12.9716
    assert ping_body["data_source"] == "DEVICE"
    assert ping_body["sync_state"] == "LIVE"

    # Real-time nearby query sorted ascending by road-adjusted distance
    nearby = client.get(
        "/nearby?lat=12.9716&lng=77.6412&radius_km=30",
        headers=mgr_headers,
    )
    assert nearby.status_code == 200, nearby.text
    n_body = nearby.json()
    assert len(n_body["nearby_vehicles"]) >= 5
    assert len(n_body["nearby_stations"]) == 3
    dists = [v["distance_km"] for v in n_body["nearby_vehicles"]]
    assert dists == sorted(dists)
    assert n_body["nearest_online_station"] is not None
