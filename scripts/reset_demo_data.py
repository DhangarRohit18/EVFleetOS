"""EV FleetOS deterministic demo reset & verification script.

Cleanly resets the database and seeds 10 EVs, 15 deliveries, 3 charging stations,
7 fleet users (1 Manager, 1 Operator, 5 Drivers), route matrix, and initial alerts.
Preserves Baileys WhatsApp auth SQLite session state across resets.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import func, select  # noqa: E402

from app.core.crypto import get_ed25519_public_key_info  # noqa: E402
from app.db.models import ChargingStation, Delivery, User, Vehicle  # noqa: E402
from app.db.seed import run_seed  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reset EV FleetOS demo database to crisp seeded state (10 EVs, 15 deliveries, 3 stations)."
    )
    parser.add_argument(
        "--with-optimize",
        action="store_true",
        help="Optionally run initial optimization pass immediately after seeding.",
    )
    args = parser.parse_args()

    summary = run_seed(reset=True)
    key_info = get_ed25519_public_key_info()

    with SessionLocal() as db:
        counts = {
            "users": db.scalar(select(func.count(User.id))) or 0,
            "vehicles": db.scalar(select(func.count(Vehicle.id))) or 0,
            "deliveries": db.scalar(select(func.count(Delivery.id))) or 0,
            "charging_stations": db.scalar(select(func.count(ChargingStation.id))) or 0,
        }

        if args.with_optimize:
            from app.db.enums import UserRole  # noqa: E402
            from app.schemas.optimization import OptimizeRequest  # noqa: E402
            from app.services.optimizer import execute_and_persist_optimization  # noqa: E402

            mgr = db.scalar(select(User).where(User.role == UserRole.MANAGER).limit(1))
            execute_and_persist_optimization(
                db,
                OptimizeRequest(),
                triggered_by_user_id=mgr.id if mgr else None,
            )

    assert counts["vehicles"] == 10, f"Expected 10 EVs, got {counts['vehicles']}"
    assert counts["deliveries"] == 15, f"Expected 15 deliveries, got {counts['deliveries']}"
    assert counts["charging_stations"] == 3, f"Expected 3 stations, got {counts['charging_stations']}"

    print("=== EV FleetOS Demo Data Reset Complete ===")
    print(f"Seeded rows   : {summary}")
    print(f"Verified DB   : {counts}")
    print(f"Ed25519 Key   : {key_info['public_key_b64']}")
    print("Demo Logins   : manager@evfleetos.in | operator@evfleetos.in | arjun.driver@evfleetos.in")
    print("Password      : EvFleet@2026 (or SEED_DEFAULT_PASSWORD in backend/.env)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
