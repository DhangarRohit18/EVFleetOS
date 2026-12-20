"""Phase 2 tests: physics energy model, OR-Tools constraints, site grid cap, and Baseline vs Optimized."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.enums import (
    ChargerType,
    ChargingStrategy,
    DataSource,
    DeliveryPriority,
    DeliveryStatus,
    StationStatus,
    SyncState,
    UserRole,
    VehicleStatus,
)
from app.db.models import (
    Assignment,
    ChargingSession,
    ChargingStation,
    Delivery,
    OptimizationRun,
    User,
    Vehicle,
)
from app.services.energy_model import compute_degradation_score, compute_trip_energy
from app.services.optimizer import run_baseline, run_optimized


def _auth_headers(client: TestClient, email: str = "manager@evfleetos.in") -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "EvFleet@2026"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_energy_model_payload_grade_and_soh_sensitivity() -> None:
    healthy_light = compute_trip_energy(
        distance_km=20.0,
        base_wh_per_km=150.0,
        battery_capacity_kwh=30.0,
        current_soc_pct=80.0,
        soh_pct=98.0,
        payload_kg=100.0,
        max_payload_kg=1000.0,
        elevation_gain_m=10.0,
    )
    degraded_heavy_uphill = compute_trip_energy(
        distance_km=20.0,
        base_wh_per_km=150.0,
        battery_capacity_kwh=30.0,
        current_soc_pct=80.0,
        soh_pct=84.0,
        payload_kg=950.0,
        max_payload_kg=1000.0,
        elevation_gain_m=180.0,
    )
    assert degraded_heavy_uphill.estimated_kwh > healthy_light.estimated_kwh
    assert degraded_heavy_uphill.projected_arrival_soc_pct < healthy_light.projected_arrival_soc_pct

    # Deep DoD + unnecessary 100% DC scores much worse than off-peak 80% AC
    dc_100 = compute_degradation_score(
        arrival_soc_pct=10.0,
        soh_pct=86.0,
        charge_kw=60.0,
        battery_capacity_kwh=30.0,
        charger_type=ChargerType.DC,
        target_soc_pct=100.0,
        unnecessary_dc=True,
        high_soc_dwell_hours=4.0,
    )
    ac_80 = compute_degradation_score(
        arrival_soc_pct=45.0,
        soh_pct=96.0,
        charge_kw=7.4,
        battery_capacity_kwh=30.0,
        charger_type=ChargerType.AC,
        target_soc_pct=80.0,
        unnecessary_dc=False,
        high_soc_dwell_hours=0.5,
    )
    assert dc_100 > ac_80 * 3.0


def test_infeasible_payload_rejection_and_explainability(
    client: TestClient, seeded_db: Session
) -> None:
    headers = _auth_headers(client)
    now = datetime.now(timezone.utc)

    # Create an impossible 5000 kg delivery exceeding every vehicle's max_payload_kg (max is 2600 kg)
    oversize_payload = {
        "order_code": "ORD-OVERSIZE-5000",
        "pickup_address": "Peenya Hub",
        "pickup_lat": 13.0285,
        "pickup_lng": 77.5197,
        "drop_address": "Bommasandra",
        "drop_lat": 12.8165,
        "drop_lng": 77.6933,
        "distance_km": 32.0,
        "est_duration_min": 60.0,
        "elevation_gain_m": 40.0,
        "payload_kg": 5000.0,
        "window_start": (now + timedelta(minutes=30)).isoformat(),
        "window_end": (now + timedelta(minutes=180)).isoformat(),
        "priority": "URGENT",
    }
    resp_del = client.post("/deliveries", json=oversize_payload, headers=headers)
    assert resp_del.status_code == 201

    opt_resp = client.post("/optimize", json={}, headers=headers)
    assert opt_resp.status_code == 200, opt_resp.text
    data = opt_resp.json()

    # Oversize 5000 kg must never be assigned
    assigned_codes = {a["order_code"] for a in data["assignments"]}
    assert "ORD-OVERSIZE-5000" not in assigned_codes
    unserved_map = {u["order_code"]: u for u in data["unserved_deliveries"]}
    assert "ORD-OVERSIZE-5000" in unserved_map
    assert "exceeds maximum fleet capacity" in unserved_map["ORD-OVERSIZE-5000"]["reason"]

    # 1850 kg order (ORD-2026-004) must only be assigned to Eicher Pro 2055 EV (2600 kg cap)
    ord_004 = next(a for a in data["assignments"] if a["order_code"] == "ORD-2026-004")
    assert ord_004["reg_number"] == "KA-01-EV-1009"
    assert ord_004["reason_text"]
    assert len(ord_004["rejected_alternatives_json"]) >= 5


def test_low_soc_rejection_and_partial_dc_topup_insertion(db_session: Session) -> None:
    """When only EV has 23% SoC (15% reserve), solver rejects direct haul and inserts partial DC top-up."""
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)  # 17:30 IST
    driver = User(
        name="Solo Driver",
        email="solo.driver@evfleetos.in",
        password_hash="hashed",
        role=UserRole.DRIVER,
        is_active=True,
    )
    db_session.add(driver)
    db_session.flush()

    low_ev = Vehicle(
        reg_number="KA-99-LOW-01",
        model="Test Cargo EV",
        battery_capacity_kwh=20.0,
        current_soc_pct=23.0,  # Only 8% usable before 15% reserve (~1.6 kWh)
        soh_pct=95.0,
        base_wh_per_km=180.0,
        min_reserve_soc_pct=15.0,
        max_payload_kg=800.0,
        max_ac_kw=7.4,
        max_dc_kw=60.0,
        status=VehicleStatus.AVAILABLE,
        last_lat=12.9352,
        last_lng=77.6245,
        assigned_driver_id=driver.id,
        data_source=DataSource.SIMULATED,
        sync_state=SyncState.LIVE,
    )
    dc_station = ChargingStation(
        name="Quick DC Bay",
        address="Koramangala Ring Rd",
        lat=12.9380,
        lng=77.6280,
        total_ports=2,
        available_ports=2,
        charger_type=ChargerType.DC,
        max_power_kw=60.0,
        site_grid_cap_kw=120.0,
        tariff_schedule_json={
            "currency": "INR",
            "bands": [
                {"label": "OFF_PEAK", "start": "00:00", "end": "06:00", "rate_inr_per_kwh": 11.0},
                {"label": "STANDARD", "start": "06:00", "end": "17:00", "rate_inr_per_kwh": 14.0},
                {"label": "PEAK", "start": "17:00", "end": "24:00", "rate_inr_per_kwh": 18.0},
            ],
        },
        status=StationStatus.ONLINE,
    )
    delivery = Delivery(
        order_code="ORD-LOWSOC-1",
        pickup_address="Point A",
        pickup_lat=12.9400,
        pickup_lng=77.6300,
        drop_address="Point B",
        drop_lat=12.9850,
        drop_lng=77.7400,
        distance_km=22.0,  # ~4.5+ kWh needed -> direct run would drop below 0%
        est_duration_min=35.0,
        elevation_gain_m=60.0,
        payload_kg=400.0,
        window_start=now + timedelta(minutes=10),
        window_end=now + timedelta(minutes=150),
        priority=DeliveryPriority.URGENT,
        status=DeliveryStatus.PENDING,
    )
    db_session.add_all([low_ev, dc_station, delivery])
    db_session.commit()

    weights = {
        "w1_energy_cost": 1.0,
        "w2_degradation": 12.0,
        "w3_peak_power": 0.6,
        "w4_late_penalty": 500.0,
    }

    # With DC station disabled, delivery MUST be rejected (never breach 15% reserve)
    plan_no_charger = run_optimized(
        all_vehicles=[low_ev],
        free_drivers=[driver],
        deliveries=[delivery],
        stations=[],
        existing_active_sessions=[],
        route_lookup={},
        ref_time=now,
        urgent_delivery_ids=set(),
        peak_tariff_multiplier=1.0,
        weights=weights,
        load_factor=0.25,
        grade_factor=1.8,
    )
    assert len(plan_no_charger.assignments) == 0
    assert len(plan_no_charger.unserved_deliveries) == 1

    # With DC station enabled, solver inserts partial DC top-up (< 100%) and completes >= 15% SoC
    plan_with_dc = run_optimized(
        all_vehicles=[low_ev],
        free_drivers=[driver],
        deliveries=[delivery],
        stations=[dc_station],
        existing_active_sessions=[],
        route_lookup={},
        ref_time=now,
        urgent_delivery_ids=set(),
        peak_tariff_multiplier=1.0,
        weights=weights,
        load_factor=0.25,
        grade_factor=1.8,
    )
    assert len(plan_with_dc.assignments) == 1
    assign = plan_with_dc.assignments[0]
    assert assign.projected_arrival_soc_pct >= low_ev.min_reserve_soc_pct
    assert "partial DC top-up" in assign.reason_text
    partial_sessions = [
        s for s in plan_with_dc.charging_sessions
        if s.charging_strategy == ChargingStrategy.PARTIAL_DC_TOPUP
    ]
    assert len(partial_sessions) >= 1
    assert partial_sessions[0].target_soc_pct <= 80.0


def test_site_grid_cap_enforcement_and_baseline_comparison(db_session: Session) -> None:
    """Verify optimizer enforces site_grid_cap_kw by staggering while baseline spikes peak_kw."""
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)  # 17:30 IST (PEAK band)
    drivers = [
        User(
            name=f"Driver {i}",
            email=f"grid.drv{i}@evfleetos.in",
            password_hash="hashed",
            role=UserRole.DRIVER,
            is_active=True,
        )
        for i in range(1, 4)
    ]
    db_session.add_all(drivers)
    db_session.flush()

    # 3 EVs all starting at 28% SoC (< 40% triggers baseline greedy DC 100% ASAP)
    evs = [
        Vehicle(
            reg_number=f"KA-GRID-0{i}",
            model="Van 40kWh",
            battery_capacity_kwh=40.0,
            current_soc_pct=28.0,
            soh_pct=94.0,
            base_wh_per_km=160.0,
            min_reserve_soc_pct=15.0,
            max_payload_kg=1000.0,
            max_ac_kw=22.0,
            max_dc_kw=50.0,
            status=VehicleStatus.AVAILABLE,
            last_lat=12.9352,
            last_lng=77.6245,
            assigned_driver_id=drivers[i - 1].id,
            data_source=DataSource.SIMULATED,
            sync_state=SyncState.LIVE,
        )
        for i in range(1, 4)
    ]

    # Tight site_grid_cap_kw = 25 kW on Depot AC (only ONE 22 kW EV can charge per slot)
    depot_ac = ChargingStation(
        name="Capped Depot AC",
        address="Depot",
        lat=12.9352,
        lng=77.6245,
        total_ports=4,
        available_ports=4,
        charger_type=ChargerType.AC,
        max_power_kw=22.0,
        site_grid_cap_kw=25.0,
        tariff_schedule_json={
            "currency": "INR",
            "bands": [
                {"label": "OFF_PEAK", "start": "00:00", "end": "06:00", "rate_inr_per_kwh": 5.5},
                {"label": "STANDARD", "start": "06:00", "end": "17:00", "rate_inr_per_kwh": 7.8},
                {"label": "PEAK", "start": "17:00", "end": "22:00", "rate_inr_per_kwh": 11.5},
                {"label": "OFF_PEAK", "start": "22:00", "end": "24:00", "rate_inr_per_kwh": 5.5},
            ],
        },
        status=StationStatus.ONLINE,
    )
    public_dc = ChargingStation(
        name="Public Peak DC",
        address="Highway",
        lat=12.9450,
        lng=77.6350,
        total_ports=4,
        available_ports=4,
        charger_type=ChargerType.DC,
        max_power_kw=60.0,
        site_grid_cap_kw=200.0,
        tariff_schedule_json={
            "currency": "INR",
            "bands": [
                {"label": "OFF_PEAK", "start": "00:00", "end": "06:00", "rate_inr_per_kwh": 12.0},
                {"label": "STANDARD", "start": "06:00", "end": "17:00", "rate_inr_per_kwh": 15.0},
                {"label": "PEAK", "start": "17:00", "end": "22:00", "rate_inr_per_kwh": 19.0},
                {"label": "OFF_PEAK", "start": "22:00", "end": "24:00", "rate_inr_per_kwh": 12.0},
            ],
        },
        status=StationStatus.ONLINE,
    )
    delivery = Delivery(
        order_code="ORD-GRID-1",
        pickup_address="Depot",
        pickup_lat=12.9352,
        pickup_lng=77.6245,
        drop_address="Indiranagar",
        drop_lat=12.9784,
        drop_lng=77.6408,
        distance_km=6.5,
        est_duration_min=20.0,
        elevation_gain_m=20.0,
        payload_kg=300.0,
        window_start=now + timedelta(minutes=10),
        window_end=now + timedelta(minutes=120),
        priority=DeliveryPriority.NORMAL,
        status=DeliveryStatus.PENDING,
    )
    db_session.add_all(evs + [depot_ac, public_dc, delivery])
    db_session.commit()

    baseline = run_baseline(
        vehicles=evs,
        free_drivers=drivers,
        deliveries=[delivery],
        stations=[depot_ac, public_dc],
        route_lookup={},
        ref_time=now,
        peak_tariff_multiplier=1.0,
        load_factor=0.25,
        grade_factor=1.8,
    )
    optimized = run_optimized(
        all_vehicles=evs,
        free_drivers=drivers,
        deliveries=[delivery],
        stations=[depot_ac, public_dc],
        existing_active_sessions=[],
        route_lookup={},
        ref_time=now,
        urgent_delivery_ids=set(),
        peak_tariff_multiplier=1.0,
        weights={
            "w1_energy_cost": 1.0,
            "w2_degradation": 12.0,
            "w3_peak_power": 0.6,
            "w4_late_penalty": 500.0,
        },
        load_factor=0.25,
        grade_factor=1.8,
    )

    assert len(optimized.charging_sessions) >= 2
    # Optimized AC Depot sessions must NEVER exceed 25 kW simultaneous site_grid_cap_kw
    assert optimized.metrics.peak_kw <= depot_ac.site_grid_cap_kw
    # Baseline triggers simultaneous greedy DC charging to 100%, creating higher peak, cost, and wear
    assert optimized.metrics.peak_kw < baseline.peak_kw
    assert optimized.metrics.cost_inr < baseline.cost_inr
    assert optimized.metrics.degradation_score < baseline.degradation_score


def test_optimize_endpoint_summary_and_route_matrix(
    client: TestClient, seeded_db: Session
) -> None:
    headers = _auth_headers(client)
    runs_before = seeded_db.scalar(select(func.count(OptimizationRun.id))) or 0

    # Mark one vehicle OFFLINE_CACHED to verify dashboard summary surfaces it
    ev_sample = seeded_db.scalar(select(Vehicle).where(Vehicle.reg_number == "KA-01-EV-1006"))
    assert ev_sample is not None
    patch_resp = client.patch(
        f"/vehicles/{ev_sample.id}",
        json={"sync_state": "OFFLINE_CACHED", "data_source": "DEVICE"},
        headers=headers,
    )
    assert patch_resp.status_code == 200

    # Run optimization with what-if override: peak tariff 1.5x
    opt_resp = client.post(
        "/optimize",
        json={"peak_tariff_multiplier": 1.5},
        headers=headers,
    )
    assert opt_resp.status_code == 200, opt_resp.text
    opt_data = opt_resp.json()

    assert opt_data["is_estimated"] is True
    assert "model-based estimates" in opt_data["estimation_disclaimer"]
    assert len(opt_data["assignments"]) >= 8
    assert len(opt_data["charging_sessions"]) >= 1
    assert opt_data["optimization_run"]["delta"]["cost_saved_inr"] > 0
    assert opt_data["optimization_run"]["delta"]["degradation_score_reduced"] > 0
    assert opt_data["optimization_run"]["delta"]["missed_windows_reduced"] >= 0
    assert opt_data["optimization_run"]["optimized"]["peak_kw"] <= 88.0

    # Verify DB persistence
    latest_run_id = opt_data["optimization_run"]["id"]
    assert seeded_db.scalar(select(func.count(OptimizationRun.id))) == runs_before + 1
    assert (
        seeded_db.scalar(
            select(func.count(Assignment.id)).where(Assignment.optimization_run_id == latest_run_id)
        )
        == len(opt_data["assignments"])
    )
    assert seeded_db.scalar(select(func.count(ChargingSession.id))) >= len(opt_data["charging_sessions"])

    # What-if override: disable Depot AC Hub (station #1) and verify sessions avoid it + alert logged
    depot = seeded_db.scalar(select(ChargingStation).where(ChargingStation.charger_type == ChargerType.AC))
    assert depot is not None
    whatif_resp = client.post(
        "/optimize",
        json={"disabled_station_ids": [depot.id], "peak_tariff_multiplier": 1.8},
        headers=headers,
    )
    assert whatif_resp.status_code == 200
    whatif_data = whatif_resp.json()
    assert all(cs["station_id"] != depot.id for cs in whatif_data["charging_sessions"])
    assert any("excluded station IDs" in al["message"] for al in whatif_data["alerts_created"])
    assert seeded_db.scalar(select(func.count(OptimizationRun.id))) == runs_before + 2

    # Dashboard summary endpoint
    sum_resp = client.get("/dashboard/summary", headers=headers)
    assert sum_resp.status_code == 200
    summary = sum_resp.json()
    assert summary["fleet_counts"]["total_vehicles"] == 10
    assert summary["fleet_counts"]["offline_cached"] == 1
    assert len(summary["offline_cached_vehicles"]) == 1
    assert summary["offline_cached_vehicles"][0]["reg_number"] == "KA-01-EV-1006"
    assert summary["latest_optimization"] is not None
    assert len(summary["charger_load_timeline"]) == 24
    assert summary["data_disclosure"]["simulated_vehicles"] == 9
    assert summary["data_disclosure"]["real_device_vehicles"] == 1

    # Route matrix cache lookup + fallback
    cached_resp = client.get(
        "/route-matrix",
        params={"origin_id": "DEPOT_KORAMANGALA", "dest_id": "STN_WHITEFIELD", "provider": "CACHE"},
        headers=headers,
    )
    assert cached_resp.status_code == 200
    assert cached_resp.json()["source"] == "DB_CACHE"
    assert cached_resp.json()["distance_km"] > 0

    fallback_resp = client.get(
        "/route-matrix",
        params={
            "origin_lat": 12.9352,
            "origin_lng": 77.6245,
            "dest_lat": 12.9784,
            "dest_lng": 77.6408,
            "provider": "CACHE",
        },
        headers=headers,
    )
    assert fallback_resp.status_code == 200
    assert fallback_resp.json()["source"] == "HAVERSINE_FALLBACK"
