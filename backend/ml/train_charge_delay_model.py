"""CLI trainer for EV FleetOS ML Charge-Delay Guard.

Usage:
    cd backend
    .venv\\Scripts\\python.exe -m ml.train_charge_delay_model
"""

from __future__ import annotations

import argparse
import json

from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.services.ml_charge_guard import train_and_save_model


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train and persist the EV FleetOS ML Charge-Delay classifier."
    )
    parser.add_argument("--samples", type=int, default=4500, help="Total training samples.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    parser.add_argument(
        "--include-db",
        action="store_true",
        default=True,
        help="Blend active DB fleet vehicle & delivery distributions alongside drive-cycle simulations.",
    )
    args = parser.parse_args()

    if args.include_db:
        init_db()
        with SessionLocal() as db:
            metadata = train_and_save_model(num_samples=args.samples, seed=args.seed, db=db)
    else:
        metadata = train_and_save_model(num_samples=args.samples, seed=args.seed, db=None)

    print("=== EV FleetOS ML Charge-Delay Classifier Trained ===")
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
