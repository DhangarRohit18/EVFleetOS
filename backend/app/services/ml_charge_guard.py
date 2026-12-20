"""ML Charge-Delay Guard: trains and serves a scikit-learn classifier to auto-DELAY low-charge requests."""

from __future__ import annotations

import json
import math
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import AlertSeverity, DeliveryStatus, StationStatus
from app.db.models import Alert, ChargingStation, Delivery, MlChargeEvaluation, Vehicle
from app.services.energy_model import compute_trip_energy, get_tariff_band_and_rate, haversine_km
from app.services.webhook_service import dispatch_bot_notifications

BACKEND_DIR = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = BACKEND_DIR / "app" / "ml_artifacts"
MODEL_PATH = ARTIFACT_DIR / "charge_delay_model.joblib"
METADATA_PATH = ARTIFACT_DIR / "charge_delay_metadata.json"

MODEL_VERSION = "rf-charge-delay-v1.0"
DEFAULT_DELAY_THRESHOLD = 0.50

FEATURE_NAMES: list[str] = [
    "current_soc_pct",
    "min_reserve_soc_pct",
    "soc_margin_pct",
    "soh_pct",
    "battery_capacity_kwh",
    "usable_kwh_above_reserve",
    "base_wh_per_km",
    "distance_km",
    "payload_ratio",
    "elevation_gain_per_km",
    "nominal_trip_kwh",
    "energy_to_usable_ratio",
]

# Archetypes matching diverse light commercial EV specs
EV_ARCHETYPES: list[dict[str, float]] = [
    {"cap_kwh": 8.5, "wh_km": 88.0, "max_payload": 500.0},
    {"cap_kwh": 10.2, "wh_km": 95.0, "max_payload": 550.0},
    {"cap_kwh": 13.0, "wh_km": 105.0, "max_payload": 688.0},
    {"cap_kwh": 21.3, "wh_km": 148.0, "max_payload": 600.0},
    {"cap_kwh": 25.6, "wh_km": 180.0, "max_payload": 1250.0},
    {"cap_kwh": 32.2, "wh_km": 195.0, "max_payload": 1700.0},
    {"cap_kwh": 44.9, "wh_km": 210.0, "max_payload": 780.0},
    {"cap_kwh": 96.0, "wh_km": 420.0, "max_payload": 2600.0},
]

_MODEL_LOCK = threading.Lock()
_CACHED_BUNDLE: Optional[dict[str, Any]] = None


@dataclass
class ChargeGuardDecision:
    should_delay: bool
    decision: str
    delay_probability: float
    ml_probability: float
    projected_arrival_soc_pct: float
    estimated_trip_kwh: float
    target_ready_soc_pct: float
    required_charge_kwh: float
    recommended_delay_min: int
    recommended_station: Optional[dict[str, Any]]
    top_risk_factors: list[str]
    reason_text: str
    model_version: str
    triggered_by: str
    is_estimated: bool = True


def build_feature_vector(
    *,
    current_soc_pct: float,
    min_reserve_soc_pct: float,
    soh_pct: float,
    battery_capacity_kwh: float,
    base_wh_per_km: float,
    max_payload_kg: float,
    distance_km: float,
    payload_kg: float,
    elevation_gain_m: float = 0.0,
    load_factor: float = 0.25,
    grade_factor: float = 1.8,
) -> tuple[np.ndarray, dict[str, float], float, float]:
    """Compute aligned numeric feature vector + physics trip estimate."""
    trip_est = compute_trip_energy(
        distance_km=max(0.0, distance_km),
        base_wh_per_km=max(1.0, base_wh_per_km),
        battery_capacity_kwh=max(0.5, battery_capacity_kwh),
        current_soc_pct=current_soc_pct,
        soh_pct=soh_pct,
        payload_kg=max(0.0, payload_kg),
        max_payload_kg=max(1.0, max_payload_kg),
        elevation_gain_m=max(0.0, elevation_gain_m),
        load_factor=load_factor,
        grade_factor=grade_factor,
    )
    soc_margin = current_soc_pct - min_reserve_soc_pct
    usable_kwh = max(0.0, soc_margin / 100.0) * battery_capacity_kwh * (max(50.0, min(soh_pct, 100.0)) / 100.0)
    payload_ratio = min(1.5, max(0.0, payload_kg / max(max_payload_kg, 1.0)))
    elev_per_km = max(0.0, elevation_gain_m) / max(distance_km, 1.0)
    energy_ratio = trip_est.estimated_kwh / max(usable_kwh, 0.05)

    feature_dict = {
        "current_soc_pct": float(current_soc_pct),
        "min_reserve_soc_pct": float(min_reserve_soc_pct),
        "soc_margin_pct": float(soc_margin),
        "soh_pct": float(soh_pct),
        "battery_capacity_kwh": float(battery_capacity_kwh),
        "usable_kwh_above_reserve": float(usable_kwh),
        "base_wh_per_km": float(base_wh_per_km),
        "distance_km": float(distance_km),
        "payload_ratio": float(payload_ratio),
        "elevation_gain_per_km": float(elev_per_km),
        "nominal_trip_kwh": float(trip_est.estimated_kwh),
        "energy_to_usable_ratio": float(energy_ratio),
    }
    vec = np.array([[feature_dict[name] for name in FEATURE_NAMES]], dtype=np.float64)
    return vec, feature_dict, trip_est.estimated_kwh, trip_est.projected_arrival_soc_pct


def generate_training_dataset(
    *,
    num_samples: int = 4500,
    seed: int = 42,
    db: Optional[Session] = None,
) -> tuple[np.ndarray, np.ndarray, dict[str, int]]:
    """Generate physics-grounded synthetic + optional DB fleet trip samples for charge-delay classification.

    Ground-truth `should_delay=1` labels trips whose realized execution under stochastic
    urban traffic, HVAC auxiliary draw, and thermal SoH resistance drops final SoC below
    `min_reserve_soc_pct` (or starts below reserve).
    """
    rng = np.random.default_rng(seed)
    settings = get_settings()

    X_rows: list[np.ndarray] = []
    y_rows: list[int] = []

    db_samples_added = 0
    if db is not None:
        vehicles = db.scalars(select(Vehicle)).all()
        deliveries = db.scalars(select(Delivery)).all()
        for veh in vehicles:
            for deliv in deliveries[:15]:
                for soc_probe in (
                    veh.current_soc_pct,
                    max(8.0, min(95.0, veh.current_soc_pct * 0.45)),
                    float(rng.uniform(14.0, 42.0)),
                ):
                    vec, _, nom_kwh, _ = build_feature_vector(
                        current_soc_pct=soc_probe,
                        min_reserve_soc_pct=veh.min_reserve_soc_pct,
                        soh_pct=veh.soh_pct,
                        battery_capacity_kwh=veh.battery_capacity_kwh,
                        base_wh_per_km=veh.base_wh_per_km,
                        max_payload_kg=veh.max_payload_kg,
                        distance_km=deliv.distance_km,
                        payload_kg=deliv.payload_kg,
                        elevation_gain_m=deliv.elevation_gain_m,
                        load_factor=settings.energy_load_factor,
                        grade_factor=settings.energy_grade_factor,
                    )
                    # Realized drive-cycle variance (HVAC/traffic/aging factor ~1.02 to 1.24)
                    realized_factor = float(np.clip(rng.normal(1.10, 0.06), 0.95, 1.32))
                    aux_kwh = float(rng.uniform(0.08, 0.45)) * (deliv.est_duration_min / 60.0)
                    realized_kwh = nom_kwh * realized_factor + aux_kwh
                    realized_post_soc = soc_probe - (realized_kwh / max(veh.battery_capacity_kwh, 0.5)) * 100.0
                    label = 1 if (soc_probe <= veh.min_reserve_soc_pct or realized_post_soc < veh.min_reserve_soc_pct) else 0
                    X_rows.append(vec[0])
                    y_rows.append(label)
                    db_samples_added += 1

    synth_needed = max(500, num_samples - db_samples_added)
    for idx in range(synth_needed):
        arch = EV_ARCHETYPES[idx % len(EV_ARCHETYPES)]
        cap_kwh = arch["cap_kwh"] * float(rng.uniform(0.92, 1.08))
        base_wh = arch["wh_km"] * float(rng.uniform(0.92, 1.08))
        max_payload = arch["max_payload"]
        soh = float(rng.uniform(78.0, 100.0))
        min_res = float(rng.choice([12.0, 15.0, 18.0, 20.0], p=[0.1, 0.65, 0.1, 0.15]))

        # Bias half of samples near decision boundary (12% - 45%) for crisp calibration
        if idx % 2 == 0:
            soc = float(rng.uniform(8.0, 48.0))
        else:
            soc = float(rng.uniform(10.0, 98.0))

        distance_km = float(rng.uniform(2.0, 65.0))
        payload_kg = float(rng.uniform(0.15, 1.02) * max_payload)
        elev_m = float(rng.uniform(0.0, 16.0) * distance_km)
        est_dur_min = max(8.0, (distance_km / float(rng.uniform(16.0, 32.0))) * 60.0)

        vec, _, nom_kwh, _ = build_feature_vector(
            current_soc_pct=soc,
            min_reserve_soc_pct=min_res,
            soh_pct=soh,
            battery_capacity_kwh=cap_kwh,
            base_wh_per_km=base_wh,
            max_payload_kg=max_payload,
            distance_km=distance_km,
            payload_kg=payload_kg,
            elevation_gain_m=elev_m,
            load_factor=settings.energy_load_factor,
            grade_factor=settings.energy_grade_factor,
        )

        # Simulated real-world uncertainty: HVAC + congestion + thermal degradation loss
        traffic_mult = float(np.clip(rng.normal(1.09, 0.065), 0.94, 1.35))
        hvac_kwh = float(rng.uniform(0.10, 1.10)) * (est_dur_min / 60.0)
        aging_loss = 1.0 + max(0.0, 100.0 - soh) * 0.0025
        realized_kwh = nom_kwh * traffic_mult * aging_loss + hvac_kwh
        realized_post_soc = soc - (realized_kwh / max(cap_kwh, 0.5)) * 100.0

        label = 1 if (soc <= min_res or realized_post_soc < min_res) else 0
        X_rows.append(vec[0])
        y_rows.append(label)

    X = np.vstack(X_rows)
    y = np.asarray(y_rows, dtype=np.int64)
    counts = {
        "total_samples": int(len(y)),
        "synthetic_samples": int(synth_needed),
        "db_derived_samples": int(db_samples_added),
        "delay_positive_count": int(y.sum()),
        "approve_negative_count": int(len(y) - y.sum()),
    }
    return X, y, counts


def train_and_save_model(
    *,
    num_samples: int = 4500,
    seed: int = 42,
    db: Optional[Session] = None,
) -> dict[str, Any]:
    """Train RandomForest charge-delay classifier, evaluate metrics, and persist joblib artifact."""
    global _CACHED_BUNDLE

    X, y, dataset_counts = generate_training_dataset(num_samples=num_samples, seed=seed, db=db)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, random_state=seed, stratify=y
    )

    clf = RandomForestClassifier(
        n_estimators=160,
        max_depth=9,
        min_samples_leaf=4,
        class_weight="balanced_subsample",
        random_state=seed,
        n_jobs=-1,
    )
    clf.fit(X_train, y_train)

    y_prob = clf.predict_proba(X_test)[:, 1]
    y_pred = (y_prob >= DEFAULT_DELAY_THRESHOLD).astype(np.int64)
    cm = confusion_matrix(y_test, y_pred).tolist()

    importances = [
        {"feature": name, "importance": round(float(imp), 4)}
        for name, imp in sorted(
            zip(FEATURE_NAMES, clf.feature_importances_),
            key=lambda pair: pair[1],
            reverse=True,
        )
    ]

    trained_at = datetime.now(timezone.utc).isoformat()
    metadata: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "algorithm": "RandomForestClassifier (scikit-learn)",
        "delay_threshold": DEFAULT_DELAY_THRESHOLD,
        "trained_at": trained_at,
        "training_data_source": (
            "HYBRID_DB_AND_SIMULATED_DRIVE_CYCLES"
            if dataset_counts["db_derived_samples"] > 0
            else "SIMULATED_PHYSICS_DRIVE_CYCLES"
        ),
        "is_estimated": True,
        "estimation_note": (
            "Model trained on EV energy physics plus simulated urban traffic, HVAC, and "
            "SoH variance drive cycles. Predictions estimate charge sufficiency and are "
            "not measured battery hardware diagnostics."
        ),
        "dataset": {
            **dataset_counts,
            "train_samples": int(len(y_train)),
            "test_samples": int(len(y_test)),
        },
        "metrics": {
            "accuracy": round(float(accuracy_score(y_test, y_pred)), 4),
            "precision": round(float(precision_score(y_test, y_pred, zero_division=0)), 4),
            "recall": round(float(recall_score(y_test, y_pred, zero_division=0)), 4),
            "f1": round(float(f1_score(y_test, y_pred, zero_division=0)), 4),
            "roc_auc": round(float(roc_auc_score(y_test, y_prob)), 4),
            "confusion_matrix": cm,
        },
        "feature_importances": importances,
    }

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    bundle = {
        "model": clf,
        "feature_names": FEATURE_NAMES,
        "metadata": metadata,
    }
    joblib.dump(bundle, MODEL_PATH, compress=3)
    METADATA_PATH.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    with _MODEL_LOCK:
        _CACHED_BUNDLE = bundle
    return metadata


def get_or_train_model_bundle(db: Optional[Session] = None) -> dict[str, Any]:
    """Load persisted model bundle from disk, training cleanly if missing."""
    global _CACHED_BUNDLE
    with _MODEL_LOCK:
        if _CACHED_BUNDLE is not None:
            return _CACHED_BUNDLE
        if MODEL_PATH.exists():
            loaded = joblib.load(MODEL_PATH)
            if isinstance(loaded, dict) and "model" in loaded and "metadata" in loaded:
                _CACHED_BUNDLE = loaded
                return loaded

    train_and_save_model(db=db)
    with _MODEL_LOCK:
        assert _CACHED_BUNDLE is not None
        return _CACHED_BUNDLE


def get_model_status_metadata(db: Optional[Session] = None) -> dict[str, Any]:
    """Return metadata and evaluation metrics for the active Charge-Delay classifier."""
    bundle = get_or_train_model_bundle(db=db)
    meta = dict(bundle["metadata"])
    meta["artifact_path"] = str(MODEL_PATH.relative_to(BACKEND_DIR).as_posix())
    return meta


def _recommend_charge_plan(
    db: Session,
    vehicle: Vehicle,
    needed_kwh: float,
) -> tuple[int, Optional[dict[str, Any]]]:
    """Estimate required charging minutes and nearest compatible station to lift SoC above safe margin."""
    if needed_kwh <= 0.05:
        return 0, None

    stations = db.scalars(
        select(ChargingStation).where(
            ChargingStation.status == StationStatus.ONLINE,
            ChargingStation.available_ports > 0,
        )
    ).all()

    now = datetime.now(timezone.utc)
    if not stations:
        charge_kw = max(vehicle.max_dc_kw, vehicle.max_ac_kw, 3.3)
        delay_min = int(math.ceil((needed_kwh / charge_kw) * 60.0)) + 10
        return delay_min, None

    v_lat = vehicle.last_lat if vehicle.last_lat is not None else 12.9352
    v_lng = vehicle.last_lng if vehicle.last_lng is not None else 77.6245

    best: Optional[tuple[float, ChargingStation, float, str, float, float]] = None
    for stn in stations:
        dist_km = haversine_km(v_lat, v_lng, stn.lat, stn.lng)
        if stn.charger_type.value == "DC" and vehicle.max_dc_kw <= 0:
            continue
        eff_kw = (
            min(vehicle.max_dc_kw, stn.max_power_kw)
            if stn.charger_type.value == "DC"
            else min(vehicle.max_ac_kw, stn.max_power_kw)
        )
        eff_kw = max(eff_kw, 3.0)
        band, rate = get_tariff_band_and_rate(stn.tariff_schedule_json, now)
        # Prefer fastest fast-recovery option when auto-delaying urgent trips cleanly vs distance/cost
        delay_min = (needed_kwh / eff_kw) * 60.0 + (dist_km / 24.0) * 60.0 + 5.0
        score = delay_min + rate * 0.5
        if best is None or score < best[0]:
            best = (score, stn, eff_kw, band, rate, round(dist_km, 2))

    if best is None:
        charge_kw = max(vehicle.max_ac_kw, 3.3)
        return int(math.ceil((needed_kwh / charge_kw) * 60.0)) + 10, None

    _, stn, eff_kw, band, rate, dist_km = best
    delay_min = max(10, int(math.ceil((needed_kwh / eff_kw) * 60.0 + (dist_km / 24.0) * 60.0 + 5.0)))
    stn_info = {
        "station_id": stn.id,
        "station_name": stn.name,
        "charger_type": stn.charger_type.value,
        "charge_kw": round(eff_kw, 1),
        "distance_km": dist_km,
        "tariff_band": band,
        "rate_inr_per_kwh": rate,
    }
    return delay_min, stn_info


def evaluate_vehicle_delivery_charge(
    db: Session,
    *,
    vehicle: Vehicle,
    distance_km: float,
    payload_kg: float,
    elevation_gain_m: float = 0.0,
) -> ChargeGuardDecision:
    """Run trained ML model + physics reserve floor on a (vehicle, delivery) request."""
    settings = get_settings()
    bundle = get_or_train_model_bundle(db=db)
    clf: RandomForestClassifier = bundle["model"]
    threshold = float(bundle["metadata"].get("delay_threshold", DEFAULT_DELAY_THRESHOLD))

    vec, fdict, trip_kwh, arr_soc = build_feature_vector(
        current_soc_pct=vehicle.current_soc_pct,
        min_reserve_soc_pct=vehicle.min_reserve_soc_pct,
        soh_pct=vehicle.soh_pct,
        battery_capacity_kwh=vehicle.battery_capacity_kwh,
        base_wh_per_km=vehicle.base_wh_per_km,
        max_payload_kg=vehicle.max_payload_kg,
        distance_km=distance_km,
        payload_kg=payload_kg,
        elevation_gain_m=elevation_gain_m,
        load_factor=settings.energy_load_factor,
        grade_factor=settings.energy_grade_factor,
    )

    ml_prob = float(clf.predict_proba(vec)[0, 1])
    physics_breach = (
        vehicle.current_soc_pct <= vehicle.min_reserve_soc_pct
        or arr_soc < vehicle.min_reserve_soc_pct
    )

    if physics_breach and ml_prob < threshold:
        effective_prob = max(ml_prob, 0.92)
        triggered_by = "PHYSICS_RESERVE_FLOOR"
    elif physics_breach and ml_prob >= threshold:
        effective_prob = ml_prob
        triggered_by = "ML_AND_PHYSICS_RESERVE"
    elif ml_prob >= threshold:
        effective_prob = ml_prob
        triggered_by = "ML_MODEL"
    else:
        effective_prob = ml_prob
        triggered_by = "PASS"

    should_delay = bool(physics_breach or ml_prob >= threshold)

    # Target SoC needed to cover trip + 10% real-world variance buffer + reserve floor
    trip_soc_pct = (trip_kwh / max(vehicle.battery_capacity_kwh, 0.5)) * 100.0
    safety_buffer_pct = 10.0
    target_soc = round(min(90.0, max(vehicle.current_soc_pct, vehicle.min_reserve_soc_pct + trip_soc_pct + safety_buffer_pct)), 1)
    required_kwh = round(
        max(0.0, ((target_soc - vehicle.current_soc_pct) / 100.0) * vehicle.battery_capacity_kwh),
        2,
    )

    factors: list[str] = []
    if fdict["soc_margin_pct"] <= 12.0:
        factors.append(
            f"Low SoC margin ({vehicle.current_soc_pct:.1f}% vs {vehicle.min_reserve_soc_pct:.0f}% reserve)"
        )
    if fdict["energy_to_usable_ratio"] >= 0.70:
        factors.append(
            f"Trip needs {trip_kwh:.2f} kWh vs {fdict['usable_kwh_above_reserve']:.2f} kWh usable above reserve"
        )
    if vehicle.soh_pct < 90.0:
        factors.append(f"Aged battery SoH ({vehicle.soh_pct:.1f}%) increases effective draw")
    if fdict["payload_ratio"] >= 0.75:
        factors.append(f"High payload load ({fdict['payload_ratio']*100:.0f}% capacity)")
    if not factors:
        factors.append(
            f"Nominal post-trip SoC {arr_soc:.1f}% (margin {arr_soc - vehicle.min_reserve_soc_pct:+.1f}%)"
        )

    if should_delay:
        delay_min, rec_stn = _recommend_charge_plan(db, vehicle, max(required_kwh, 1.5))
        stn_txt = (
            f" Suggested charger: {rec_stn['station_name']} ({rec_stn['charger_type']} "
            f"{rec_stn['charge_kw']} kW, ~{delay_min} min to {target_soc:.0f}% SoC)."
            if rec_stn
            else f" Charge ~{required_kwh:.2f} kWh (~{delay_min} min) to {target_soc:.0f}% SoC before departure."
        )
        reason_text = (
            f"AUTO-DELAYED ({effective_prob * 100:.0f}% delay risk, {triggered_by}): "
            f"{vehicle.reg_number} at {vehicle.current_soc_pct:.1f}% SoC projects {arr_soc:.1f}% "
            f"for {distance_km:.1f} km / {payload_kg:.0f} kg ({trip_kwh:.2f} kWh).{stn_txt}"
        )
        decision = "AUTO_DELAYED"
    else:
        delay_min = 0
        rec_stn = None
        reason_text = (
            f"APPROVED ({(1.0 - effective_prob) * 100:.0f}% charge confidence): "
            f"{vehicle.reg_number} at {vehicle.current_soc_pct:.1f}% SoC projects {arr_soc:.1f}% "
            f"after {trip_kwh:.2f} kWh trip (reserve {vehicle.min_reserve_soc_pct:.0f}%)."
        )
        decision = "APPROVED"

    return ChargeGuardDecision(
        should_delay=should_delay,
        decision=decision,
        delay_probability=round(effective_prob, 4),
        ml_probability=round(ml_prob, 4),
        projected_arrival_soc_pct=round(arr_soc, 2),
        estimated_trip_kwh=round(trip_kwh, 3),
        target_ready_soc_pct=target_soc,
        required_charge_kwh=required_kwh,
        recommended_delay_min=delay_min,
        recommended_station=rec_stn,
        top_risk_factors=factors[:3],
        reason_text=reason_text,
        model_version=MODEL_VERSION,
        triggered_by=triggered_by,
        is_estimated=True,
    )


def apply_charge_guard_to_delivery(
    db: Session,
    *,
    delivery: Delivery,
    vehicle: Vehicle,
    trigger_source: str,
    emit_alert_on_delay: bool = True,
) -> tuple[ChargeGuardDecision, dict[str, Any]]:
    """Evaluate a (vehicle, delivery) request and automatically mark DELAYED if charge is insufficient."""
    from datetime import timedelta

    decision = evaluate_vehicle_delivery_charge(
        db,
        vehicle=vehicle,
        distance_km=delivery.distance_km,
        payload_kg=delivery.payload_kg,
        elevation_gain_m=delivery.elevation_gain_m,
    )

    if decision.should_delay:
        delivery.status = DeliveryStatus.DELAYED
        if decision.recommended_delay_min > 0:
            now = datetime.now(timezone.utc)
            deferred_start = now + timedelta(minutes=decision.recommended_delay_min)
            w_start = delivery.window_start
            if w_start.tzinfo is None:
                w_start = w_start.replace(tzinfo=timezone.utc)
            w_end = delivery.window_end
            if w_end.tzinfo is None:
                w_end = w_end.replace(tzinfo=timezone.utc)
            if deferred_start > w_start:
                span = max(timedelta(minutes=max(30, int(delivery.est_duration_min + 20))), w_end - w_start)
                delivery.window_start = deferred_start
                if deferred_start + timedelta(minutes=max(20, int(delivery.est_duration_min))) > w_end:
                    delivery.window_end = deferred_start + span

    eval_row = MlChargeEvaluation(
        vehicle_id=vehicle.id,
        delivery_id=delivery.id,
        trigger_source=trigger_source,
        should_delay=decision.should_delay,
        decision=decision.decision,
        delay_probability=decision.delay_probability,
        projected_arrival_soc_pct=decision.projected_arrival_soc_pct,
        estimated_trip_kwh=decision.estimated_trip_kwh,
        recommended_delay_min=decision.recommended_delay_min,
        recommended_station_name=(
            decision.recommended_station["station_name"] if decision.recommended_station else None
        ),
        model_version=decision.model_version,
        reason_text=decision.reason_text,
        is_estimated=True,
    )
    db.add(eval_row)
    db.flush()

    if decision.should_delay and emit_alert_on_delay:
        alert_msg = (
            f"ML Charge Guard auto-DELAYED {delivery.order_code} on {vehicle.reg_number}: "
            f"{decision.reason_text}"
        )
        al = Alert(
            severity=AlertSeverity.WARNING,
            message=alert_msg,
            vehicle_id=vehicle.id,
            delivery_id=delivery.id,
            timestamp=datetime.now(timezone.utc),
        )
        db.add(al)
        db.flush()
        dispatch_bot_notifications(
            db,
            message=alert_msg,
            event_type="ML_CHARGE_AUTO_DELAY",
            alert_id=al.id,
            user=delivery.assigned_driver or vehicle.assigned_driver,
            extra_payload={
                "vehicle_id": vehicle.id,
                "delivery_id": delivery.id,
                "delay_probability": decision.delay_probability,
                "recommended_delay_min": decision.recommended_delay_min,
            },
            include_dashboard=True,
        )

    assessment_dict = {
        "id": eval_row.id,
        "vehicle_id": vehicle.id,
        "delivery_id": delivery.id,
        "trigger_source": trigger_source,
        "should_delay": decision.should_delay,
        "decision": decision.decision,
        "delay_probability": decision.delay_probability,
        "ml_probability": decision.ml_probability,
        "projected_arrival_soc_pct": decision.projected_arrival_soc_pct,
        "estimated_trip_kwh": decision.estimated_trip_kwh,
        "target_ready_soc_pct": decision.target_ready_soc_pct,
        "required_charge_kwh": decision.required_charge_kwh,
        "recommended_delay_min": decision.recommended_delay_min,
        "recommended_station": decision.recommended_station,
        "top_risk_factors": decision.top_risk_factors,
        "reason_text": decision.reason_text,
        "model_version": decision.model_version,
        "triggered_by": decision.triggered_by,
        "is_estimated": decision.is_estimated,
        "created_at": eval_row.created_at,
    }
    return decision, assessment_dict

