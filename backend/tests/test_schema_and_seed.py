"""Tests for SQLAlchemy IPO schema creation, foreign keys, and realistic fleet seeding."""

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.db.enums import ChargerType, DataSource, UserRole
from app.db.init_db import init_db
from app.db.models import (
    Alert,
    ChargingSession,
    ChargingStation,
    Delivery,
    NotificationLog,
    RouteMatrix,
    User,
    Vehicle,
)
from app.db.seed import seed_session

EXPECTED_TABLES = {
    "users",
    "vehicles",
    "deliveries",
    "charging_stations",
    "route_matrix",
    "assignments",
    "charging_sessions",
    "sync_events",
    "alerts",
    "notification_logs",
    "optimization_runs",
}


def test_all_ipo_tables_created(db_session: Session) -> None:
    inspector = inspect(db_session.get_bind())
    table_names = set(inspector.get_table_names())
    assert EXPECTED_TABLES.issubset(table_names)

    # Re-running init_db should remain completely idempotent
    result = init_db(db_session.get_bind())
    assert EXPECTED_TABLES.issubset(set(result["tables"]))


def test_seed_creates_expected_fleet_and_is_idempotent(db_session: Session) -> None:
    first_summary = seed_session(db_session)
    assert first_summary["users"] == 7
    assert first_summary["vehicles"] == 10
    assert first_summary["charging_stations"] == 3
    assert first_summary["deliveries"] == 15
    assert first_summary["route_matrix"] > 0

    users = db_session.scalars(select(User)).all()
    roles = [u.role for u in users]
    assert roles.count(UserRole.MANAGER) == 1
    assert roles.count(UserRole.OPERATOR) == 1
    assert roles.count(UserRole.DRIVER) == 5

    vehicles = db_session.scalars(select(Vehicle)).all()
    assert len(vehicles) == 10
    assert all(84.0 <= v.soh_pct <= 99.0 for v in vehicles)
    assert all(20.0 <= v.current_soc_pct <= 95.0 for v in vehicles)
    assert len({v.battery_capacity_kwh for v in vehicles}) >= 6
    assert len({v.max_payload_kg for v in vehicles}) >= 5
    assert all(v.data_source == DataSource.SIMULATED for v in vehicles)

    stations = db_session.scalars(select(ChargingStation)).all()
    assert len(stations) == 3
    assert sum(1 for s in stations if s.charger_type == ChargerType.AC) == 1
    assert sum(1 for s in stations if s.charger_type == ChargerType.DC) == 2
    for station in stations:
        bands = station.tariff_schedule_json["bands"]
        labels = {b["label"] for b in bands}
        assert "OFF_PEAK" in labels and "PEAK" in labels

    deliveries = db_session.scalars(select(Delivery)).all()
    assert len(deliveries) == 15
    assert db_session.scalar(select(RouteMatrix).limit(1)) is not None
    assert db_session.scalar(select(ChargingSession).limit(1)) is not None
    assert db_session.scalar(select(Alert).limit(1)) is not None
    assert db_session.scalar(select(NotificationLog).limit(1)) is not None

    # Second seed run must not insert duplicates
    second_summary = seed_session(db_session)
    assert all(count == 0 for count in second_summary.values())
