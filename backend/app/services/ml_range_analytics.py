"""EV Range Predictor & Historical Fleet Telemetry Analytics merged from Trip_Telemetry_5000.csv."""

from __future__ import annotations

import math
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import LabelEncoder, StandardScaler
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import User, Vehicle

BACKEND_DIR = Path(__file__).resolve().parents[2]
CSV_PATH = BACKEND_DIR / "ml" / "data" / "Trip_Telemetry_5000.csv"
ARTIFACT_DIR = BACKEND_DIR / "app" / "ml_artifacts"
RANGE_MODEL_PATH = ARTIFACT_DIR / "range_regressor.joblib"

RANGE_MODEL_VERSION = "rf-range-csv5000-v1.0"
CAT_FEATURES = ["road_type", "car_type"]
NUM_FEATURES = [
    "battery_percentage",
    "speed_kmph",
    "load_weight_kg",
    "battery_capacity_kwh",
    "motor_efficiency",
    "tire_health_percent",
    "battery_health_percent",
    "distance_travelled_km",
    "energy_consumed_kwh",
]
TARGET_COL = "remaining_range_km"

ROAD_TYPE_MAP = {
    "city": "Urban",
    "urban": "Urban",
    "highway": "Highway",
    "mixed": "Mixed",
    "rural": "Rural",
}
CAR_TYPE_MAP = {
    "hatchback": "Hatchback",
    "sedan": "Sedan",
    "suv": "SUV",
    "crossover": "Crossover",
}

_RANGE_LOCK = threading.Lock()
_CACHED_RANGE_BUNDLE: Optional[dict[str, Any]] = None


@lru_cache(maxsize=1)
def _load_telemetry_dataframe() -> pd.DataFrame:
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"Telemetry dataset missing at {CSV_PATH}")
    df = pd.read_csv(CSV_PATH)
    df["road_type"] = df["road_type"].astype(str).str.strip().str.title()
    df["car_type"] = df["car_type"].astype(str).str.strip().str.title()
    return df


def train_and_save_range_model(seed: int = 42) -> dict[str, Any]:
    """Train RandomForestRegressor on Trip_Telemetry_5000.csv and compute real held-out metrics."""
    global _CACHED_RANGE_BUNDLE

    raw_df = _load_telemetry_dataframe()
    df = raw_df.dropna(subset=[TARGET_COL, *NUM_FEATURES, *CAT_FEATURES]).copy()
    df = df[df[TARGET_COL] >= 0]

    encoders: dict[str, LabelEncoder] = {}
    for col in CAT_FEATURES:
        le = LabelEncoder()
        df[col + "_enc"] = le.fit_transform(df[col].astype(str))
        encoders[col] = le

    feat_cols = NUM_FEATURES + [c + "_enc" for c in CAT_FEATURES]
    X = df[feat_cols].to_numpy(dtype=np.float64)
    y = df[TARGET_COL].to_numpy(dtype=np.float64)

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    X_train, X_test, y_train, y_test = train_test_split(
        X_scaled, y, test_size=0.20, random_state=seed
    )

    rf = RandomForestRegressor(
        n_estimators=160,
        max_depth=12,
        min_samples_split=4,
        min_samples_leaf=2,
        max_features="sqrt",
        random_state=seed,
        n_jobs=-1,
    )
    rf.fit(X_train, y_train)

    y_pred = rf.predict(X_test)
    r2 = float(r2_score(y_test, y_pred))
    mae = float(mean_absolute_error(y_test, y_pred))
    rmse = float(math.sqrt(mean_squared_error(y_test, y_pred)))

    importances = [
        {"feature": name, "importance": round(float(imp), 4)}
        for name, imp in sorted(
            zip(feat_cols, rf.feature_importances_),
            key=lambda item: item[1],
            reverse=True,
        )
    ]

    metadata: dict[str, Any] = {
        "model_version": RANGE_MODEL_VERSION,
        "algorithm": "RandomForestRegressor (scikit-learn)",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_data_source": "TRIP_TELEMETRY_5000_CSV_DATASET",
        "is_estimated": True,
        "estimation_note": (
            "Model trained on Trip_Telemetry_5000.csv (simulated historical telemetry dataset); "
            "all range estimates and confidence bounds are statistical approximations."
        ),
        "sample_size": int(len(df)),
        "train_samples": int(len(y_train)),
        "test_samples": int(len(y_test)),
        "metrics": {
            "r2": round(r2, 4),
            "mae_km": round(mae, 2),
            "rmse_km": round(rmse, 2),
        },
        "feature_importances": importances,
    }

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    bundle = {
        "model": rf,
        "scaler": scaler,
        "encoders": encoders,
        "features": feat_cols,
        "metadata": metadata,
    }
    joblib.dump(bundle, RANGE_MODEL_PATH, compress=3)
    with _RANGE_LOCK:
        _CACHED_RANGE_BUNDLE = bundle
    return metadata


def get_or_train_range_bundle() -> dict[str, Any]:
    global _CACHED_RANGE_BUNDLE
    with _RANGE_LOCK:
        if _CACHED_RANGE_BUNDLE is not None:
            return _CACHED_RANGE_BUNDLE
        if RANGE_MODEL_PATH.exists():
            loaded = joblib.load(RANGE_MODEL_PATH)
            if isinstance(loaded, dict) and "model" in loaded:
                _CACHED_RANGE_BUNDLE = loaded
                return loaded
    train_and_save_range_model()
    with _RANGE_LOCK:
        assert _CACHED_RANGE_BUNDLE is not None
        return _CACHED_RANGE_BUNDLE


def get_range_model_status() -> dict[str, Any]:
    bundle = get_or_train_range_bundle()
    return dict(bundle["metadata"])


def predict_ev_range(
    *,
    battery_percentage: float,
    speed_kmph: float = 42.0,
    passengers: int = 1,
    load_weight_kg: Optional[float] = None,
    battery_capacity_kwh: float = 30.2,
    motor_efficiency: float = 92.0,
    tire_health_percent: float = 85.0,
    battery_health_percent: float = 92.0,
    road_type: str = "Urban",
    car_type: str = "Sedan",
    distance_travelled_km: float = 45.0,
    energy_consumed_kwh: float = 6.5,
    planned_trip_km: Optional[float] = None,
) -> dict[str, Any]:
    bundle = get_or_train_range_bundle()
    rf: RandomForestRegressor = bundle["model"]
    scaler: StandardScaler = bundle["scaler"]
    encoders: dict[str, LabelEncoder] = bundle["encoders"]
    meta: dict[str, Any] = bundle["metadata"]

    road_norm = ROAD_TYPE_MAP.get(road_type.strip().lower(), "Urban")
    car_norm = CAR_TYPE_MAP.get(car_type.strip().lower(), "Sedan")

    road_le = encoders["road_type"]
    car_le = encoders["car_type"]
    road_enc = int(
        road_le.transform([road_norm if road_norm in road_le.classes_ else road_le.classes_[0]])[0]
    )
    car_enc = int(
        car_le.transform([car_norm if car_norm in car_le.classes_ else car_le.classes_[0]])[0]
    )

    eff_load_kg = float(load_weight_kg) if load_weight_kg is not None else float(50 + max(0, passengers) * 70)

    if battery_percentage <= 0.0:
        pred_km = 0.0
        std_km = 0.0
        lo_km = 0.0
        hi_km = 0.0
    else:
        row = np.array(
            [[
                float(battery_percentage),
                float(speed_kmph),
                eff_load_kg,
                float(battery_capacity_kwh),
                float(motor_efficiency),
                float(tire_health_percent),
                float(battery_health_percent),
                float(distance_travelled_km),
                float(energy_consumed_kwh),
                float(road_enc),
                float(car_enc),
            ]],
            dtype=np.float64,
        )
        row_scaled = scaler.transform(row)
        tree_preds = np.array([tree.predict(row_scaled)[0] for tree in rf.estimators_], dtype=np.float64)
        pred_km = max(0.0, round(float(np.mean(tree_preds)), 1))
        std_km = round(float(np.std(tree_preds)), 1)
        lo_km = max(0.0, round(pred_km - std_km, 1))
        hi_km = round(pred_km + std_km, 1)

    if battery_percentage <= 0:
        batt_status = "Depleted"
    elif battery_percentage < 15:
        batt_status = "Critical"
    elif battery_percentage < 25:
        batt_status = "Low"
    elif battery_percentage < 50:
        batt_status = "Moderate"
    elif battery_percentage < 85:
        batt_status = "Good"
    else:
        batt_status = "Optimal"

    should_delay = False
    reason_text = f"Estimated remaining range ~{pred_km:.1f} km ({lo_km:.1f}-{hi_km:.1f} km 1-sigma CI)."
    if planned_trip_km is not None:
        safe_usable_km = max(0.0, pred_km * 0.85)
        if planned_trip_km > safe_usable_km:
            should_delay = True
            reason_text = (
                f"AUTO-DELAY RECOMMENDED: Trip needs {planned_trip_km:.1f} km vs. "
                f"{pred_km:.1f} km predicted range ({safe_usable_km:.1f} km with 15% safety buffer)."
            )
        else:
            reason_text = (
                f"RANGE SUFFICIENT: Predicted {pred_km:.1f} km covers {planned_trip_km:.1f} km "
                f"trip within 15% safety margin."
            )

    return {
        "predicted_range_km": pred_km,
        "confidence_interval": {"low_km": lo_km, "high_km": hi_km},
        "std_km": std_km,
        "battery_status": batt_status,
        "should_delay": should_delay,
        "reason_text": reason_text,
        "model_metrics": meta["metrics"],
        "model_version": meta["model_version"],
        "is_estimated": True,
    }


def compute_telemetry_analytics(db: Session) -> dict[str, Any]:
    """Build combined Live DB + Trip_Telemetry_5000.csv Battery, Behavior & Cost analytics."""
    vehicles = db.scalars(select(Vehicle).order_by(Vehicle.id.asc())).all()
    drivers = {u.id: u for u in db.scalars(select(User)).all()}

    # 1. Live DB fleet battery & range snapshot
    live_vehicles = []
    for v in vehicles:
        usable_kwh = max(0.0, ((v.current_soc_pct - v.min_reserve_soc_pct) / 100.0) * v.battery_capacity_kwh)
        eff_wh_km = v.base_wh_per_km * (100.0 / max(v.soh_pct, 50.0))
        est_range_km = round((usable_kwh * 1000.0) / max(eff_wh_km, 1.0), 1)
        drv = drivers.get(v.assigned_driver_id) if v.assigned_driver_id else None
        live_vehicles.append(
            {
                "id": v.id,
                "reg_number": v.reg_number,
                "model": v.model,
                "driver_name": drv.name if drv else "Unassigned",
                "soc_pct": round(v.current_soc_pct, 1),
                "soh_pct": round(v.soh_pct, 1),
                "battery_capacity_kwh": v.battery_capacity_kwh,
                "est_safe_range_km": est_range_km,
                "status": v.status.value,
                "data_source": v.data_source.value,
                "sync_state": v.sync_state.value,
            }
        )

    live_summary = {
        "total_vehicles": len(vehicles),
        "avg_soc_pct": round(sum(v.current_soc_pct for v in vehicles) / max(len(vehicles), 1), 1),
        "avg_soh_pct": round(sum(v.soh_pct for v in vehicles) / max(len(vehicles), 1), 1),
        "critical_count": sum(1 for v in vehicles if v.current_soc_pct < 20.0),
        "warning_count": sum(1 for v in vehicles if 20.0 <= v.current_soc_pct < 50.0),
        "healthy_count": sum(1 for v in vehicles if v.current_soc_pct >= 50.0),
        "vehicles": live_vehicles,
    }

    # 2. Trip_Telemetry_5000.csv historical/synthetic dataset analytics (sourced from sharsh07-dev/evapp)
    df = _load_telemetry_dataframe()
    latest_per_veh = df.drop_duplicates(subset=["vehicle_id"], keep="first")

    drv_grp = (
        df.groupby("driver_id", as_index=False)
        .agg(
            avg_score=("driver_score", "mean"),
            harsh_braking=("harsh_braking_count", "sum"),
            sudden_accel=("sudden_acceleration_count", "sum"),
            overspeed=("overspeed_count", "sum"),
            avg_speed=("speed_kmph", "mean"),
            cost_per_km=("cost_per_km", "mean"),
            total_cost=("total_trip_cost", "sum"),
            trip_count=("driver_score", "count"),
        )
        .sort_values("avg_score", ascending=False)
    )

    month_order = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]
    month_short = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    monthly_trends = []
    for full_m, short_m in zip(month_order, month_short):
        sub = df[df["month"] == full_m]
        if len(sub) > 0:
            monthly_trends.append(
                {
                    "month": short_m,
                    "energy_kwh": round(float(sub["energy_consumed_kwh"].sum()), 1),
                    "energy_cost_inr": round(float(sub["daily_energy_cost"].sum()), 1),
                    "maintenance_cost_inr": round(float(sub["maintenance_cost_rs"].sum()), 1),
                }
            )

    driver_rows = [
        {
            "driver_id": str(r["driver_id"]),
            "avg_score": round(float(r["avg_score"]), 1),
            "harsh_braking": int(r["harsh_braking"]),
            "sudden_accel": int(r["sudden_accel"]),
            "overspeed": int(r["overspeed"]),
            "avg_speed_kmph": round(float(r["avg_speed"]), 1),
            "cost_per_km": round(float(r["cost_per_km"]), 2),
            "total_cost_inr": round(float(r["total_cost"]), 1),
            "trips": int(r["trip_count"]),
        }
        for _, r in drv_grp.head(15).iterrows()
    ]

    veh_rows = [
        {
            "vehicle_id": str(r["vehicle_id"]),
            "model": str(r["vehicle_model"]),
            "driver_id": str(r["driver_id"]),
            "battery_pct": round(float(r["battery_percentage"]), 1),
            "health_pct": round(float(r["battery_health_percent"]), 1),
            "temp_c": round(float(r["battery_temperature"]), 1),
            "voltage_v": round(float(r["battery_voltage"]), 1),
            "cycles": int(r["charging_cycles"]),
            "charging_status": str(r["charging_status"]),
            "battery_alert": bool(r["battery_alert_flag"]),
            "maintenance_alert": str(r["maintenance_alert"]) if pd.notna(r["maintenance_alert"]) else "None",
        }
        for _, r in latest_per_veh.sort_values("battery_percentage").head(20).iterrows()
    ]

    dataset_summary = {
        "data_source": "TRIP_TELEMETRY_5000_CSV_SIMULATED",
        "is_estimated": True,
        "record_count": int(len(df)),
        "unique_vehicles": int(df["vehicle_id"].nunique()),
        "unique_drivers": int(df["driver_id"].nunique()),
        "avg_battery_pct": round(float(df["battery_percentage"].mean()), 1),
        "avg_eco_score": round(float(df["driver_score"].mean()), 1),
        "high_risk_trips": int((df["driver_score"] < 50).sum()),
        "total_overspeed_events": int(df["overspeed_count"].sum()),
        "total_harsh_braking": int(df["harsh_braking_count"].sum()),
        "total_energy_kwh": round(float(df["energy_consumed_kwh"].sum()), 1),
        "total_trip_cost_inr": round(float(df["total_trip_cost"].sum()), 1),
        "total_maintenance_cost_inr": round(float(df["maintenance_cost_rs"].sum()), 1),
        "avg_cost_per_km_inr": round(float(df["cost_per_km"].mean()), 2),
        "monthly_trends": monthly_trends,
        "driver_leaderboard": driver_rows,
        "battery_health_sample": veh_rows,
    }

    return {
        "live_fleet": live_summary,
        "dataset_analytics": dataset_summary,
        "data_disclosure": (
            "Live fleet vehicles reflect active EV FleetOS database records (labeled SIMULATED vs DEVICE). "
            "Extended multi-month Battery/Behavior/Cost telemetry aggregates derive from the merged "
            "Trip_Telemetry_5000.csv simulated dataset (sharsh07-dev/evapp)."
        ),
    }
