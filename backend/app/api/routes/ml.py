"""ML Charge-Delay Guard API endpoints: inspect model metrics, retrain, and score trips."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user_or_bot, require_roles
from app.db.enums import DataSource, SyncState, UserRole, VehicleStatus
from app.db.models import Delivery, MlChargeEvaluation, User, Vehicle
from app.db.session import get_db
from app.schemas.ml import (
    MlChargeGuardEvaluationOut,
    MlModelStatusOut,
    MlPredictRequest,
    MlRangePredictOut,
    MlRangePredictRequest,
    MlTrainRequest,
)
from app.services.ml_charge_guard import (
    evaluate_vehicle_delivery_charge,
    get_model_status_metadata,
    train_and_save_model,
)
from app.services.ml_range_analytics import (
    compute_telemetry_analytics,
    get_range_model_status,
    predict_ev_range,
)

router = APIRouter(prefix="/ml", tags=["ML Charge-Delay Guard"])

ADMIN_MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER)


def _serialize_recent_evals(db: Session, limit: int = 12) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(MlChargeEvaluation)
        .order_by(MlChargeEvaluation.created_at.desc(), MlChargeEvaluation.id.desc())
        .limit(limit)
    ).all()
    veh_map = {v.id: v.reg_number for v in db.scalars(select(Vehicle)).all()}
    del_map = {d.id: d.order_code for d in db.scalars(select(Delivery)).all()}
    return [
        {
            "id": r.id,
            "vehicle_id": r.vehicle_id,
            "reg_number": veh_map.get(r.vehicle_id) if r.vehicle_id else None,
            "delivery_id": r.delivery_id,
            "order_code": del_map.get(r.delivery_id) if r.delivery_id else None,
            "trigger_source": r.trigger_source,
            "should_delay": r.should_delay,
            "decision": r.decision,
            "delay_probability": r.delay_probability,
            "projected_arrival_soc_pct": r.projected_arrival_soc_pct,
            "recommended_delay_min": r.recommended_delay_min,
            "recommended_station_name": r.recommended_station_name,
            "reason_text": r.reason_text,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get(
    "/charge-guard/status",
    response_model=MlModelStatusOut,
    summary="Inspect trained ML Charge-Delay classifier metrics, feature importances & recent auto-delays",
)
def get_ml_charge_guard_status(
    limit: int = Query(default=12, ge=1, le=50),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> MlModelStatusOut:
    meta = get_model_status_metadata(db=db)
    recent = _serialize_recent_evals(db, limit=limit)
    return MlModelStatusOut(**meta, recent_evaluations=recent)


@router.post(
    "/charge-guard/train",
    response_model=MlModelStatusOut,
    summary="Train/retrain the scikit-learn Charge-Delay classifier and return held-out evaluation metrics",
)
def retrain_ml_charge_guard(
    payload: MlTrainRequest = MlTrainRequest(),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*ADMIN_MANAGER_ROLES)),
) -> MlModelStatusOut:
    train_and_save_model(
        num_samples=payload.samples,
        seed=payload.seed,
        db=db if payload.include_db else None,
    )
    meta = get_model_status_metadata(db=db)
    recent = _serialize_recent_evals(db, limit=12)
    return MlModelStatusOut(**meta, recent_evaluations=recent)


@router.post(
    "/charge-guard/predict",
    response_model=MlChargeGuardEvaluationOut,
    summary="Evaluate EV battery charge sufficiency for a delivery request using trained ML model",
)
def predict_charge_guard(
    payload: MlPredictRequest,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> MlChargeGuardEvaluationOut:
    base_veh: Vehicle
    if payload.vehicle_id is not None:
        found = db.get(Vehicle, payload.vehicle_id)
        if found is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Vehicle {payload.vehicle_id} not found.",
            )
        # Copy values into detached proxy so optional UI slider overrides do not mutate DB
        base_veh = Vehicle(
            id=found.id,
            reg_number=found.reg_number,
            model=found.model,
            battery_capacity_kwh=payload.battery_capacity_kwh or found.battery_capacity_kwh,
            current_soc_pct=(
                payload.current_soc_pct if payload.current_soc_pct is not None else found.current_soc_pct
            ),
            soh_pct=payload.soh_pct or found.soh_pct,
            base_wh_per_km=payload.base_wh_per_km or found.base_wh_per_km,
            min_reserve_soc_pct=(
                payload.min_reserve_soc_pct
                if payload.min_reserve_soc_pct is not None
                else found.min_reserve_soc_pct
            ),
            max_payload_kg=payload.max_payload_kg or found.max_payload_kg,
            max_ac_kw=found.max_ac_kw,
            max_dc_kw=found.max_dc_kw,
            status=found.status,
            last_lat=found.last_lat,
            last_lng=found.last_lng,
            data_source=found.data_source,
            sync_state=found.sync_state,
        )
    else:
        base_veh = Vehicle(
            reg_number="WHATIF-EV",
            model="Custom Spec",
            battery_capacity_kwh=payload.battery_capacity_kwh or 21.3,
            current_soc_pct=payload.current_soc_pct if payload.current_soc_pct is not None else 25.0,
            soh_pct=payload.soh_pct or 92.0,
            base_wh_per_km=payload.base_wh_per_km or 150.0,
            min_reserve_soc_pct=(
                payload.min_reserve_soc_pct if payload.min_reserve_soc_pct is not None else 15.0
            ),
            max_payload_kg=payload.max_payload_kg or 600.0,
            max_ac_kw=3.3,
            max_dc_kw=22.0,
            status=VehicleStatus.AVAILABLE,
            last_lat=12.9352,
            last_lng=77.6245,
            data_source=DataSource.SIMULATED,
            sync_state=SyncState.LIVE,
        )

    delivery = db.get(Delivery, payload.delivery_id) if payload.delivery_id is not None else None
    if payload.delivery_id is not None and delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Delivery {payload.delivery_id} not found.",
        )

    dist_km = payload.distance_km if payload.distance_km is not None else (delivery.distance_km if delivery else 14.0)
    payload_kg = payload.payload_kg if payload.payload_kg is not None else (delivery.payload_kg if delivery else 420.0)
    elev_m = (
        payload.elevation_gain_m
        if payload.elevation_gain_m is not None
        else (delivery.elevation_gain_m if delivery else 45.0)
    )

    decision = evaluate_vehicle_delivery_charge(
        db,
        vehicle=base_veh,
        distance_km=dist_km,
        payload_kg=payload_kg,
        elevation_gain_m=elev_m,
    )
    return MlChargeGuardEvaluationOut(
        vehicle_id=payload.vehicle_id,
        delivery_id=payload.delivery_id,
        trigger_source="API_PREVIEW",
        should_delay=decision.should_delay,
        decision=decision.decision,
        delay_probability=decision.delay_probability,
        ml_probability=decision.ml_probability,
        projected_arrival_soc_pct=decision.projected_arrival_soc_pct,
        estimated_trip_kwh=decision.estimated_trip_kwh,
        target_ready_soc_pct=decision.target_ready_soc_pct,
        required_charge_kwh=decision.required_charge_kwh,
        recommended_delay_min=decision.recommended_delay_min,
        recommended_station=decision.recommended_station,
        top_risk_factors=decision.top_risk_factors,
        reason_text=decision.reason_text,
        model_version=decision.model_version,
        triggered_by=decision.triggered_by,
        is_estimated=decision.is_estimated,
    )


@router.get(
    "/range-status",
    summary="Inspect EV Range Regressor metrics trained on Trip_Telemetry_5000.csv",
)
def get_range_ml_status(
    _: User = Depends(get_current_user_or_bot),
) -> dict[str, Any]:
    return get_range_model_status()


@router.post(
    "/range-predict",
    response_model=MlRangePredictOut,
    summary="Predict remaining EV range (km) and check planned trip delay sufficiency",
)
def predict_range_endpoint(
    payload: MlRangePredictRequest,
    _: User = Depends(get_current_user_or_bot),
) -> MlRangePredictOut:
    res = predict_ev_range(**payload.model_dump())
    return MlRangePredictOut(**res)


@router.get(
    "/telemetry-analytics",
    summary="Fleet Battery Health, Driver Behavior & Cost analytics combining DB and Trip_Telemetry_5000.csv",
)
def get_telemetry_analytics(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> dict[str, Any]:
    return compute_telemetry_analytics(db)

