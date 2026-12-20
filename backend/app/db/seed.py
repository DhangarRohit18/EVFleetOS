"""Idempotent realistic seed data for EV FleetOS (Phase 1)."""

from __future__ import annotations

import argparse
import math
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.base import Base
from app.db.enums import (
    AlertSeverity,
    ChargerType,
    ChargingSessionStatus,
    ChargingStrategy,
    DataSource,
    DeliveryPriority,
    DeliveryStatus,
    NotificationChannel,
    NotificationStatus,
    SourceChannel,
    StationStatus,
    SyncEventType,
    SyncState,
    SyncStatus,
    UserRole,
    VehicleStatus,
)
from app.db.init_db import init_db
from app.db.models import (
    Alert,
    Assignment,
    ChargingSession,
    ChargingStation,
    Delivery,
    MlChargeEvaluation,
    NotificationLog,
    OptimizationRun,
    RouteMatrix,
    SyncEvent,
    User,
    Vehicle,
)
from app.db.session import SessionLocal, engine as default_engine


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _build_polyline(lat1: float, lng1: float, lat2: float, lng2: float) -> list[list[float]]:
    mid_lat = round((lat1 + lat2) / 2.0 + 0.0025, 6)
    mid_lng = round((lng1 + lng2) / 2.0 - 0.0025, 6)
    return [[lat1, lng1], [mid_lat, mid_lng], [lat2, lng2]]


def seed_session(db: Session) -> dict[str, int]:
    """Populate realistic EV fleet records into the provided SQLAlchemy session."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    default_pw = os.getenv("SEED_DEFAULT_PASSWORD", "EvFleet@2026")
    pw_hash = hash_password(default_pw)

    counts = {
        "users": 0,
        "vehicles": 0,
        "charging_stations": 0,
        "deliveries": 0,
        "route_matrix": 0,
        "charging_sessions": 0,
        "optimization_runs": 0,
        "assignments": 0,
        "sync_events": 0,
        "ml_evaluations": 0,
        "alerts": 0,
        "notification_logs": 0,
    }

    # 1. Users: 1 Manager, 1 Operator, 5 Drivers (real demo driver WhatsApp = +919699080943)
    user_specs = [
        {
            "name": "Meera Nair",
            "email": "manager@evfleetos.in",
            "role": UserRole.MANAGER,
            "phone": "+910000000101",
            "whatsapp_jid": None,
            "telegram_chat_id": None,
        },
        {
            "name": "Rohan Kulkarni",
            "email": "operator@evfleetos.in",
            "role": UserRole.OPERATOR,
            "phone": "+910000000102",
            "whatsapp_jid": None,
            "telegram_chat_id": None,
        },
        {
            "name": "Arjun Gowda",
            "email": "arjun.driver@evfleetos.in",
            "role": UserRole.DRIVER,
            "phone": "+919699080943",
            "whatsapp_jid": "919699080943@s.whatsapp.net",
            "telegram_chat_id": "1000201",
        },
        {
            "name": "Karthik Rao",
            "email": "karthik.driver@evfleetos.in",
            "role": UserRole.DRIVER,
            "phone": "+910000000202",
            "whatsapp_jid": None,
            "telegram_chat_id": "1000202",
        },
        {
            "name": "Priya Sharma",
            "email": "priya.driver@evfleetos.in",
            "role": UserRole.DRIVER,
            "phone": "+910000000203",
            "whatsapp_jid": None,
            "telegram_chat_id": "1000203",
        },
        {
            "name": "Vikram Hegde",
            "email": "vikram.driver@evfleetos.in",
            "role": UserRole.DRIVER,
            "phone": "+910000000204",
            "whatsapp_jid": None,
            "telegram_chat_id": "1000204",
        },
        {
            "name": "Deepak Verma",
            "email": "deepak.driver@evfleetos.in",
            "role": UserRole.DRIVER,
            "phone": "+910000000205",
            "whatsapp_jid": None,
            "telegram_chat_id": "1000205",
        },
    ]

    users_by_email: dict[str, User] = {}
    for spec in user_specs:
        existing = db.scalar(select(User).where(User.email == spec["email"]))
        if existing is None:
            existing = User(
                name=spec["name"],
                email=spec["email"],
                password_hash=pw_hash,
                role=spec["role"],
                phone=spec["phone"],
                whatsapp_jid=spec["whatsapp_jid"],
                telegram_chat_id=spec["telegram_chat_id"],
                is_active=True,
            )
            db.add(existing)
            counts["users"] += 1
        users_by_email[spec["email"]] = existing
    db.flush()

    drivers = [
        users_by_email["arjun.driver@evfleetos.in"],
        users_by_email["karthik.driver@evfleetos.in"],
        users_by_email["priya.driver@evfleetos.in"],
        users_by_email["vikram.driver@evfleetos.in"],
        users_by_email["deepak.driver@evfleetos.in"],
    ]

    # 2. Charging Stations: 1 Depot AC hub + 2 public DC fast-charge stations
    station_specs = [
        {
            "name": "Koramangala Depot AC Hub",
            "address": "4th Block Depot Yard, Koramangala, Bengaluru",
            "lat": 12.9352,
            "lng": 77.6245,
            "total_ports": 8,
            "available_ports": 7,
            "charger_type": ChargerType.AC,
            "max_power_kw": 22.0,
            "site_grid_cap_kw": 88.0,
            "status": StationStatus.ONLINE,
            "tariff_schedule_json": {
                "currency": "INR",
                "bands": [
                    {"label": "OFF_PEAK", "start": "00:00", "end": "06:00", "rate_inr_per_kwh": 5.5},
                    {"label": "STANDARD", "start": "06:00", "end": "17:00", "rate_inr_per_kwh": 7.8},
                    {"label": "PEAK", "start": "17:00", "end": "22:00", "rate_inr_per_kwh": 10.8},
                    {"label": "OFF_PEAK", "start": "22:00", "end": "24:00", "rate_inr_per_kwh": 5.5},
                ],
            },
        },
        {
            "name": "Whitefield Express DC Plaza",
            "address": "ITPL Main Rd, Whitefield, Bengaluru",
            "lat": 12.9698,
            "lng": 77.7500,
            "total_ports": 4,
            "available_ports": 4,
            "charger_type": ChargerType.DC,
            "max_power_kw": 60.0,
            "site_grid_cap_kw": 180.0,
            "status": StationStatus.ONLINE,
            "tariff_schedule_json": {
                "currency": "INR",
                "bands": [
                    {"label": "OFF_PEAK", "start": "00:00", "end": "07:00", "rate_inr_per_kwh": 12.2},
                    {"label": "STANDARD", "start": "07:00", "end": "18:00", "rate_inr_per_kwh": 15.4},
                    {"label": "PEAK", "start": "18:00", "end": "23:00", "rate_inr_per_kwh": 18.9},
                    {"label": "OFF_PEAK", "start": "23:00", "end": "24:00", "rate_inr_per_kwh": 12.2},
                ],
            },
        },
        {
            "name": "Peenya Industrial Fast-Charge",
            "address": "Tumkur Rd Stage II, Peenya, Bengaluru",
            "lat": 13.0285,
            "lng": 77.5197,
            "total_ports": 6,
            "available_ports": 5,
            "charger_type": ChargerType.DC,
            "max_power_kw": 120.0,
            "site_grid_cap_kw": 360.0,
            "status": StationStatus.ONLINE,
            "tariff_schedule_json": {
                "currency": "INR",
                "bands": [
                    {"label": "OFF_PEAK", "start": "00:00", "end": "06:00", "rate_inr_per_kwh": 11.5},
                    {"label": "STANDARD", "start": "06:00", "end": "17:00", "rate_inr_per_kwh": 14.6},
                    {"label": "PEAK", "start": "17:00", "end": "22:00", "rate_inr_per_kwh": 17.9},
                    {"label": "OFF_PEAK", "start": "22:00", "end": "24:00", "rate_inr_per_kwh": 11.5},
                ],
            },
        },
    ]

    stations_by_name: dict[str, ChargingStation] = {}
    for spec in station_specs:
        existing = db.scalar(select(ChargingStation).where(ChargingStation.name == spec["name"]))
        if existing is None:
            existing = ChargingStation(**spec)
            db.add(existing)
            counts["charging_stations"] += 1
        stations_by_name[spec["name"]] = existing
    db.flush()

    depot_station = stations_by_name["Koramangala Depot AC Hub"]

    # 3. Vehicles: 10 heterogeneous EVs (SoH 84-99%, SoC 20-95%, mixed capacities & payloads)
    vehicle_specs = [
        {
            "reg_number": "KA-01-EV-1001",
            "model": "Tata Ace EV",
            "battery_capacity_kwh": 21.3,
            "current_soc_pct": 88.0,
            "soh_pct": 97.5,
            "base_wh_per_km": 145.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 600.0,
            "max_ac_kw": 3.3,
            "max_dc_kw": 22.0,
            "status": VehicleStatus.ON_TRIP,
            "last_lat": 12.9395,
            "last_lng": 77.6290,
            "assigned_driver_id": drivers[0].id,
        },
        {
            "reg_number": "KA-01-EV-1002",
            "model": "Tata Ace EV",
            "battery_capacity_kwh": 21.3,
            "current_soc_pct": 32.0,
            "soh_pct": 91.0,
            "base_wh_per_km": 152.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 600.0,
            "max_ac_kw": 3.3,
            "max_dc_kw": 22.0,
            "status": VehicleStatus.AVAILABLE,
            "last_lat": 12.9352,
            "last_lng": 77.6245,
            "assigned_driver_id": drivers[1].id,
        },
        {
            "reg_number": "KA-01-EV-1003",
            "model": "Euler HiLoad EV",
            "battery_capacity_kwh": 13.0,
            "current_soc_pct": 78.0,
            "soh_pct": 95.0,
            "base_wh_per_km": 105.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 688.0,
            "max_ac_kw": 3.3,
            "max_dc_kw": 0.0,
            "status": VehicleStatus.ON_TRIP,
            "last_lat": 12.9784,
            "last_lng": 77.6408,
            "assigned_driver_id": drivers[2].id,
        },
        {
            "reg_number": "KA-01-EV-1004",
            "model": "Mahindra Treo Zor",
            "battery_capacity_kwh": 10.2,
            "current_soc_pct": 21.0,
            "soh_pct": 84.5,
            "base_wh_per_km": 95.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 550.0,
            "max_ac_kw": 3.3,
            "max_dc_kw": 0.0,
            "status": VehicleStatus.CHARGING,
            "last_lat": depot_station.lat,
            "last_lng": depot_station.lng,
            "assigned_driver_id": drivers[3].id,
        },
        {
            "reg_number": "KA-01-EV-1005",
            "model": "Switch IeV4",
            "battery_capacity_kwh": 32.2,
            "current_soc_pct": 94.0,
            "soh_pct": 98.5,
            "base_wh_per_km": 195.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 1700.0,
            "max_ac_kw": 7.4,
            "max_dc_kw": 45.0,
            "status": VehicleStatus.AVAILABLE,
            "last_lat": 12.9355,
            "last_lng": 77.6248,
            "assigned_driver_id": drivers[4].id,
        },
        {
            "reg_number": "KA-01-EV-1006",
            "model": "Switch IeV3",
            "battery_capacity_kwh": 25.6,
            "current_soc_pct": 54.0,
            "soh_pct": 88.0,
            "base_wh_per_km": 180.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 1250.0,
            "max_ac_kw": 7.4,
            "max_dc_kw": 35.0,
            "status": VehicleStatus.AVAILABLE,
            "last_lat": 13.0160,
            "last_lng": 77.5512,
            "assigned_driver_id": None,
        },
        {
            "reg_number": "KA-01-EV-1007",
            "model": "Altigreen neEV Tez",
            "battery_capacity_kwh": 11.0,
            "current_soc_pct": 67.0,
            "soh_pct": 92.5,
            "base_wh_per_km": 98.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 550.0,
            "max_ac_kw": 3.3,
            "max_dc_kw": 15.0,
            "status": VehicleStatus.AVAILABLE,
            "last_lat": 12.9141,
            "last_lng": 77.6412,
            "assigned_driver_id": None,
        },
        {
            "reg_number": "KA-01-EV-1008",
            "model": "BYD T3 Cargo Van",
            "battery_capacity_kwh": 44.9,
            "current_soc_pct": 95.0,
            "soh_pct": 99.0,
            "base_wh_per_km": 210.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 780.0,
            "max_ac_kw": 11.0,
            "max_dc_kw": 60.0,
            "status": VehicleStatus.AVAILABLE,
            "last_lat": 12.9690,
            "last_lng": 77.7485,
            "assigned_driver_id": None,
        },
        {
            "reg_number": "KA-01-EV-1009",
            "model": "Eicher Pro 2055 EV",
            "battery_capacity_kwh": 96.0,
            "current_soc_pct": 45.0,
            "soh_pct": 86.0,
            "base_wh_per_km": 420.0,
            "min_reserve_soc_pct": 20.0,
            "max_payload_kg": 2600.0,
            "max_ac_kw": 22.0,
            "max_dc_kw": 120.0,
            "status": VehicleStatus.AVAILABLE,
            "last_lat": 13.0280,
            "last_lng": 77.5205,
            "assigned_driver_id": None,
        },
        {
            "reg_number": "KA-01-EV-1010",
            "model": "Piaggio Ape E-Xtra FX",
            "battery_capacity_kwh": 8.5,
            "current_soc_pct": 20.0,
            "soh_pct": 84.0,
            "base_wh_per_km": 88.0,
            "min_reserve_soc_pct": 15.0,
            "max_payload_kg": 500.0,
            "max_ac_kw": 3.0,
            "max_dc_kw": 0.0,
            "status": VehicleStatus.MAINTENANCE,
            "last_lat": depot_station.lat,
            "last_lng": depot_station.lng,
            "assigned_driver_id": None,
        },
    ]

    vehicles_by_reg: dict[str, Vehicle] = {}
    for spec in vehicle_specs:
        existing = db.scalar(select(Vehicle).where(Vehicle.reg_number == spec["reg_number"]))
        if existing is None:
            existing = Vehicle(
                **spec,
                last_seen_at=now - timedelta(minutes=2),
                data_source=DataSource.SIMULATED,
                sync_state=SyncState.LIVE,
            )
            db.add(existing)
            counts["vehicles"] += 1
        vehicles_by_reg[spec["reg_number"]] = existing
    db.flush()

    # 4. Deliveries: 15 deliveries (tight + normal time windows)
    delivery_specs = [
        ("ORD-2026-001", "Koramangala Depot", 12.9352, 77.6245, "Indiranagar 100ft Rd", 12.9784, 77.6408, 6.8, 22.0, 34.0, 320.0, 20, 60, DeliveryPriority.URGENT, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-002", "HSR Layout Sector 2", 12.9121, 77.6446, "Electronic City Phase 1", 12.8452, 77.6602, 11.4, 30.0, 42.0, 480.0, 30, 75, DeliveryPriority.URGENT, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-003", "Whitefield Hub", 12.9698, 77.7500, "Marathahalli Bridge", 12.9591, 77.6974, 7.6, 25.0, 24.0, 640.0, 45, 165, DeliveryPriority.NORMAL, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-004", "Peenya Industrial Area", 13.0285, 77.5197, "Yeshwanthpur Market", 13.0250, 77.5340, 5.2, 18.0, 18.0, 1850.0, 60, 180, DeliveryPriority.URGENT, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-005", "Koramangala Depot", 12.9352, 77.6245, "MG Road Utility Block", 12.9756, 77.6066, 6.2, 24.0, 28.0, 240.0, 30, 70, DeliveryPriority.URGENT, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-006", "Jayanagar 4th Block", 12.9299, 77.5838, "Banashankari Stage 2", 12.9255, 77.5468, 5.8, 20.0, 22.0, 410.0, 60, 210, DeliveryPriority.NORMAL, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-007", "Bellandur EcoSpace", 12.9279, 77.6762, "Sarjapur Wipro Gate", 12.9102, 77.6844, 4.9, 16.0, 15.0, 280.0, 90, 240, DeliveryPriority.LOW, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-008", "Yeshwanthpur Market", 13.0250, 77.5340, "Hebbal Ring Rd", 13.0358, 77.5970, 9.6, 26.0, 55.0, 1120.0, 45, 135, DeliveryPriority.NORMAL, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-009", "Hebbal Ring Rd", 13.0358, 77.5970, "Yelahanka New Town", 13.1007, 77.5963, 10.4, 28.0, 68.0, 950.0, 75, 220, DeliveryPriority.NORMAL, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-010", "Electronic City Phase 1", 12.8452, 77.6602, "Bommasandra Industrial", 12.8165, 77.6933, 6.4, 19.0, 14.0, 1550.0, 50, 110, DeliveryPriority.URGENT, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-011", "Indiranagar 100ft Rd", 12.9784, 77.6408, "Whitefield Hub", 12.9698, 77.7500, 15.2, 42.0, 78.0, 520.0, 60, 150, DeliveryPriority.NORMAL, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-012", "Koramangala Depot", 12.9352, 77.6245, "Whitefield Hub", 12.9698, 77.7500, 18.8, 52.0, 112.0, 710.0, 90, 240, DeliveryPriority.LOW, DeliveryStatus.PENDING, None, None),
        ("ORD-2026-013", "Koramangala Depot", 12.9352, 77.6245, "Jayanagar 4th Block", 12.9299, 77.5838, 5.4, 19.0, 20.0, 210.0, -180, -90, DeliveryPriority.NORMAL, DeliveryStatus.COMPLETED, vehicles_by_reg["KA-01-EV-1002"].id, drivers[1].id),
        ("ORD-2026-014", "Koramangala Depot", 12.9352, 77.6245, "HSR Layout Sector 2", 12.9121, 77.6446, 4.8, 16.0, 16.0, 390.0, -15, 45, DeliveryPriority.URGENT, DeliveryStatus.IN_PROGRESS, vehicles_by_reg["KA-01-EV-1001"].id, drivers[0].id),
        ("ORD-2026-015", "Indiranagar 100ft Rd", 12.9784, 77.6408, "MG Road Utility Block", 12.9756, 77.6066, 5.1, 18.0, 22.0, 440.0, -10, 50, DeliveryPriority.NORMAL, DeliveryStatus.IN_PROGRESS, vehicles_by_reg["KA-01-EV-1003"].id, drivers[2].id),
    ]

    deliveries_by_code: dict[str, Delivery] = {}
    for item in delivery_specs:
        (
            order_code,
            p_addr,
            p_lat,
            p_lng,
            d_addr,
            d_lat,
            d_lng,
            dist_km,
            dur_min,
            elev_m,
            payload_kg,
            w_start_off,
            w_end_off,
            prio,
            d_status,
            v_id,
            drv_id,
        ) = item
        existing = db.scalar(select(Delivery).where(Delivery.order_code == order_code))
        if existing is None:
            existing = Delivery(
                order_code=order_code,
                pickup_address=p_addr,
                pickup_lat=p_lat,
                pickup_lng=p_lng,
                drop_address=d_addr,
                drop_lat=d_lat,
                drop_lng=d_lng,
                distance_km=dist_km,
                est_duration_min=dur_min,
                elevation_gain_m=elev_m,
                payload_kg=payload_kg,
                window_start=now + timedelta(minutes=w_start_off),
                window_end=now + timedelta(minutes=w_end_off),
                priority=prio,
                status=d_status,
                assigned_vehicle_id=v_id,
                assigned_driver_id=drv_id,
                source_channel=SourceChannel.SEED,
            )
            db.add(existing)
            counts["deliveries"] += 1
        deliveries_by_code[order_code] = existing
    db.flush()

    # 5. Preload Route Matrix (Depot <-> Stations <-> Delivery Pickups & Drops)
    nodes: dict[str, tuple[float, float]] = {
        "DEPOT_KORAMANGALA": (12.9352, 77.6245),
        "STN_WHITEFIELD": (12.9698, 77.7500),
        "STN_PEENYA": (13.0285, 77.5197),
    }
    for code, deliv in deliveries_by_code.items():
        nodes[f"{code}_PICKUP"] = (deliv.pickup_lat, deliv.pickup_lng)
        nodes[f"{code}_DROP"] = (deliv.drop_lat, deliv.drop_lng)

    existing_pairs = set(
        db.execute(select(RouteMatrix.origin_id, RouteMatrix.dest_id)).all()
    )

    hub_keys = ["DEPOT_KORAMANGALA", "STN_WHITEFIELD", "STN_PEENYA"]
    pairs_to_seed: set[tuple[str, str]] = set()
    for a in hub_keys:
        for b in nodes:
            if a != b:
                pairs_to_seed.add((a, b))
                pairs_to_seed.add((b, a))
    for code in deliveries_by_code:
        pairs_to_seed.add((f"{code}_PICKUP", f"{code}_DROP"))
        pairs_to_seed.add((f"{code}_DROP", f"{code}_PICKUP"))

    for origin_id, dest_id in sorted(pairs_to_seed):
        if (origin_id, dest_id) in existing_pairs:
            continue
        lat1, lng1 = nodes[origin_id]
        lat2, lng2 = nodes[dest_id]
        crow_km = _haversine_km(lat1, lng1, lat2, lng2)
        road_km = round(max(0.8, crow_km * 1.32), 2)
        dur_min = round(max(4.0, (road_km / 24.0) * 60.0), 1)
        elev_m = round(abs(lat2 - lat1) * 420.0 + abs(lng2 - lng1) * 260.0, 1)
        db.add(
            RouteMatrix(
                origin_id=origin_id,
                dest_id=dest_id,
                distance_km=road_km,
                duration_min=dur_min,
                elevation_gain_m=elev_m,
                polyline_json=_build_polyline(lat1, lng1, lat2, lng2),
            )
        )
        counts["route_matrix"] += 1

    # 6. Charging sessions (COMPLETED + ACTIVE + SCHEDULED off-peak AC/DC slots for Gantt & Load Curve)
    ev4 = vehicles_by_reg["KA-01-EV-1004"]
    ev2 = vehicles_by_reg["KA-01-EV-1002"]
    ev6 = vehicles_by_reg["KA-01-EV-1006"]
    ev9 = vehicles_by_reg["KA-01-EV-1009"]
    whitefield_stn = stations_by_name["Whitefield Express DC Plaza"]
    peenya_stn = stations_by_name["Peenya Industrial Fast-Charge"]

    if db.scalar(select(ChargingSession.id).limit(1)) is None:
        db.add_all(
            [
                ChargingSession(
                    vehicle_id=ev4.id,
                    station_id=depot_station.id,
                    port_no=1,
                    start_time=now - timedelta(minutes=25),
                    end_time=now + timedelta(minutes=95),
                    start_soc_pct=18.0,
                    target_soc_pct=85.0,
                    planned_kwh=6.83,
                    estimated_cost_inr=37.57,
                    charging_strategy=ChargingStrategy.OFF_PEAK_AC,
                    status=ChargingSessionStatus.ACTIVE,
                    data_source=DataSource.SIMULATED,
                    is_estimated=True,
                ),
                ChargingSession(
                    vehicle_id=ev2.id,
                    station_id=depot_station.id,
                    port_no=2,
                    start_time=now + timedelta(minutes=120),
                    end_time=now + timedelta(minutes=260),
                    start_soc_pct=32.0,
                    target_soc_pct=80.0,
                    planned_kwh=10.22,
                    estimated_cost_inr=56.21,
                    charging_strategy=ChargingStrategy.CHARGE_LATE,
                    status=ChargingSessionStatus.SCHEDULED,
                    data_source=DataSource.SIMULATED,
                    is_estimated=True,
                ),
                ChargingSession(
                    vehicle_id=ev9.id,
                    station_id=peenya_stn.id,
                    port_no=1,
                    start_time=now + timedelta(minutes=45),
                    end_time=now + timedelta(minutes=80),
                    start_soc_pct=45.0,
                    target_soc_pct=78.0,
                    planned_kwh=31.68,
                    estimated_cost_inr=462.53,
                    charging_strategy=ChargingStrategy.PARTIAL_DC_TOPUP,
                    status=ChargingSessionStatus.SCHEDULED,
                    data_source=DataSource.SIMULATED,
                    is_estimated=True,
                ),
                ChargingSession(
                    vehicle_id=ev6.id,
                    station_id=whitefield_stn.id,
                    port_no=2,
                    start_time=now - timedelta(minutes=210),
                    end_time=now - timedelta(minutes=165),
                    start_soc_pct=24.0,
                    target_soc_pct=80.0,
                    planned_kwh=14.34,
                    estimated_cost_inr=174.95,
                    charging_strategy=ChargingStrategy.PARTIAL_DC_TOPUP,
                    status=ChargingSessionStatus.COMPLETED,
                    data_source=DataSource.SIMULATED,
                    is_estimated=True,
                ),
            ]
        )
        counts["charging_sessions"] += 4

    # 7. Initial explainable optimization run & historical assignments (leaves PENDING deliveries ready for live demo)
    manager = users_by_email["manager@evfleetos.in"]
    if db.scalar(select(OptimizationRun.id).limit(1)) is None:
        seed_run = OptimizationRun(
            triggered_by_user_id=manager.id,
            baseline_total_kwh=48.6,
            baseline_cost_inr=612.4,
            baseline_peak_kw=126.4,
            baseline_missed_windows=1,
            baseline_degradation_score=29.8,
            optimized_total_kwh=39.4,
            optimized_cost_inr=368.9,
            optimized_peak_kw=74.8,
            optimized_missed_windows=0,
            optimized_degradation_score=11.4,
            is_estimated=True,
            timestamp=now - timedelta(minutes=30),
        )
        db.add(seed_run)
        db.flush()
        counts["optimization_runs"] += 1

        ev1 = vehicles_by_reg["KA-01-EV-1001"]
        ev3 = vehicles_by_reg["KA-01-EV-1003"]
        db.add_all(
            [
                Assignment(
                    optimization_run_id=seed_run.id,
                    delivery_id=deliveries_by_code["ORD-2026-014"].id,
                    vehicle_id=ev1.id,
                    driver_id=drivers[0].id,
                    estimated_kwh=0.92,
                    projected_arrival_soc_pct=83.7,
                    estimated_cost_inr=7.18,
                    degradation_score=1.4,
                    reason_text=(
                        "Assigned KA-01-EV-1001: meets 390 kg payload on HSR urgent leg, finishes at 83.7% SoC. "
                        "Rejected KA-01-EV-1004 (21% SoC / charging), KA-01-EV-1010 (maintenance)."
                    ),
                    rejected_alternatives_json=[
                        {"reg_number": "KA-01-EV-1004", "reason": "Vehicle CHARGING at 21% SoC"},
                        {"reg_number": "KA-01-EV-1010", "reason": "Vehicle in MAINTENANCE (20% SoC)"},
                    ],
                    is_estimated=True,
                ),
                Assignment(
                    optimization_run_id=seed_run.id,
                    delivery_id=deliveries_by_code["ORD-2026-015"].id,
                    vehicle_id=ev3.id,
                    driver_id=drivers[2].id,
                    estimated_kwh=0.69,
                    projected_arrival_soc_pct=72.7,
                    estimated_cost_inr=5.38,
                    degradation_score=1.2,
                    reason_text=(
                        "Assigned KA-01-EV-1003: positioned at Indiranagar origin (0.0 km deadhead), finishes at 72.7% SoC."
                    ),
                    rejected_alternatives_json=[
                        {"reg_number": "KA-01-EV-1002", "reason": "Higher deadhead distance & lower SoC (32%)"},
                    ],
                    is_estimated=True,
                ),
                Assignment(
                    optimization_run_id=seed_run.id,
                    delivery_id=deliveries_by_code["ORD-2026-013"].id,
                    vehicle_id=ev2.id,
                    driver_id=drivers[1].id,
                    estimated_kwh=0.91,
                    projected_arrival_soc_pct=68.5,
                    estimated_cost_inr=5.01,
                    degradation_score=1.6,
                    reason_text=(
                        "Completed leg via KA-01-EV-1002 before mid-shift AC schedule (off-peak recharge deferred cleanly)."
                    ),
                    rejected_alternatives_json=[
                        {"reg_number": "KA-01-EV-1009", "reason": "Over-provisioned heavy pack for 210 kg cargo"},
                    ],
                    is_estimated=True,
                ),
            ]
        )
        counts["assignments"] += 3

    # 8. Seed initial operational alerts + cross-channel NotificationLogs (DASHBOARD, WHATSAPP, TELEGRAM)
    if (db.scalar(select(Alert.id).limit(1))) is None:
        alert_1 = Alert(
            severity=AlertSeverity.WARNING,
            message="KA-01-EV-1004 at 21% SoC (SIMULATED); charging on Depot AC Port 1.",
            vehicle_id=ev4.id,
            is_acknowledged=False,
            timestamp=now - timedelta(minutes=15),
        )
        alert_2 = Alert(
            severity=AlertSeverity.CRITICAL,
            message="KA-01-EV-1010 in MAINTENANCE with 20% SoC and 84% SoH.",
            vehicle_id=vehicles_by_reg["KA-01-EV-1010"].id,
            is_acknowledged=False,
            timestamp=now - timedelta(minutes=10),
        )
        alert_3 = Alert(
            severity=AlertSeverity.INFO,
            message="ORD-2026-001 marked URGENT with tight 40-minute window.",
            delivery_id=deliveries_by_code["ORD-2026-001"].id,
            is_acknowledged=False,
            timestamp=now - timedelta(minutes=5),
        )
        db.add_all([alert_1, alert_2, alert_3])
        db.flush()
        counts["alerts"] += 3

        db.add_all(
            [
                NotificationLog(
                    alert_id=alert_2.id,
                    user_id=manager.id,
                    channel=NotificationChannel.DASHBOARD,
                    recipient=manager.email,
                    message=alert_2.message,
                    delivery_status=NotificationStatus.SENT,
                    timestamp=now - timedelta(minutes=9),
                ),
                NotificationLog(
                    alert_id=alert_1.id,
                    user_id=drivers[3].id,
                    channel=NotificationChannel.WHATSAPP,
                    recipient=drivers[3].whatsapp_jid or drivers[3].phone,
                    message="EV FleetOS: KA-01-EV-1004 scheduled on Koramangala Depot AC Port 1 (off-peak ₹5.5/kWh to 85% SoC).",
                    delivery_status=NotificationStatus.SENT,
                    timestamp=now - timedelta(minutes=8),
                ),
                NotificationLog(
                    alert_id=alert_3.id,
                    user_id=manager.id,
                    channel=NotificationChannel.TELEGRAM,
                    recipient="manager-ops-channel",
                    message="OR-Tools Baseline vs Optimized ready: peak depot draw capped at 74.8 kW (under 88 kW ceiling).",
                    delivery_status=NotificationStatus.SENT,
                    timestamp=now - timedelta(minutes=6),
                ),
            ]
        )
        counts["notification_logs"] += 3

    # 9. Seed QR & Offline-Replay Audit Events + ML Charge Guard audit history
    if db.scalar(select(SyncEvent.id).limit(1)) is None:
        ev1 = vehicles_by_reg["KA-01-EV-1001"]
        db.add_all(
            [
                SyncEvent(
                    idempotency_key="00000000-0000-4000-8000-000000000101",
                    event_type=SyncEventType.QR_HANDOVER,
                    vehicle_id=ev1.id,
                    driver_id=drivers[0].id,
                    delivery_id=deliveries_by_code["ORD-2026-014"].id,
                    payload_json={"vehicle_reg": "KA-01-EV-1001", "verified_ed25519": True},
                    device_timestamp=now - timedelta(minutes=32),
                    received_at=now - timedelta(minutes=32),
                    was_offline_queued=False,
                    sync_status=SyncStatus.APPLIED,
                ),
                SyncEvent(
                    idempotency_key="00000000-0000-4000-8000-000000000102",
                    event_type=SyncEventType.BAY_CHECKIN,
                    vehicle_id=ev4.id,
                    driver_id=drivers[3].id,
                    delivery_id=None,
                    payload_json={"station": "Koramangala Depot AC Hub", "port": 1, "soc_pct": 18.0},
                    device_timestamp=now - timedelta(minutes=25),
                    received_at=now - timedelta(minutes=25),
                    was_offline_queued=False,
                    sync_status=SyncStatus.APPLIED,
                ),
                SyncEvent(
                    idempotency_key="00000000-0000-4000-8000-000000000103",
                    event_type=SyncEventType.DELIVERY_STATUS,
                    vehicle_id=ev2.id,
                    driver_id=drivers[1].id,
                    delivery_id=deliveries_by_code["ORD-2026-013"].id,
                    payload_json={"order_code": "ORD-2026-013", "status": "COMPLETED", "note": "Basement handover synced"},
                    device_timestamp=now - timedelta(minutes=95),
                    received_at=now - timedelta(minutes=91),
                    was_offline_queued=True,
                    sync_status=SyncStatus.APPLIED,
                ),
            ]
        )
        counts["sync_events"] += 3

    if db.scalar(select(MlChargeEvaluation.id).limit(1)) is None:
        ev1 = vehicles_by_reg["KA-01-EV-1001"]
        db.add_all(
            [
                MlChargeEvaluation(
                    vehicle_id=ev1.id,
                    delivery_id=deliveries_by_code["ORD-2026-014"].id,
                    trigger_source="SEED_AUDIT",
                    should_delay=False,
                    decision="APPROVE",
                    delay_probability=0.04,
                    projected_arrival_soc_pct=83.7,
                    estimated_trip_kwh=0.92,
                    recommended_delay_min=0,
                    recommended_station_name=depot_station.name,
                    model_version="rf-charge-delay-v1.0",
                    reason_text="Modeled SoC remains 83.7% (well above 15% reserve); safe to dispatch.",
                    is_estimated=True,
                    created_at=now - timedelta(minutes=31),
                ),
                MlChargeEvaluation(
                    vehicle_id=ev4.id,
                    delivery_id=deliveries_by_code["ORD-2026-005"].id,
                    trigger_source="SEED_AUDIT",
                    should_delay=True,
                    decision="DELAY",
                    delay_probability=0.94,
                    projected_arrival_soc_pct=8.4,
                    estimated_trip_kwh=1.29,
                    recommended_delay_min=45,
                    recommended_station_name=depot_station.name,
                    model_version="rf-charge-delay-v1.0",
                    reason_text="Predicted arrival SoC 8.4% breaches 15% safety floor; recharge on Koramangala Depot AC Hub first.",
                    is_estimated=True,
                    created_at=now - timedelta(minutes=18),
                ),
            ]
        )
        counts["ml_evaluations"] += 2

    db.commit()
    return counts


def run_seed(reset: bool = False) -> dict[str, int]:
    """Initialize schema and seed realistic EV FleetOS data."""
    if reset:
        Base.metadata.drop_all(bind=default_engine)
    init_db(default_engine)
    with SessionLocal() as db:
        return seed_session(db)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed realistic EV FleetOS data.")
    parser.add_argument("--reset", action="store_true", help="Reset database before seeding.")
    args = parser.parse_args()
    summary = run_seed(reset=args.reset)
    print(f"Seed complete: {summary}")


if __name__ == "__main__":
    main()
