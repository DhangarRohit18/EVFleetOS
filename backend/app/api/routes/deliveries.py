"""Delivery CRUD and status mutation endpoints."""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.idempotency import (
    check_existing_idempotency,
    compute_request_fingerprint,
    record_sync_event,
    resolve_idempotency_key,
)
from app.core.security import get_current_user_or_bot, require_roles
from app.db.enums import (
    AlertSeverity,
    DeliveryPriority,
    DeliveryStatus,
    SourceChannel,
    SyncEventType,
    UserRole,
)
from app.db.models import Alert, Delivery, MlChargeEvaluation, User, Vehicle
from app.db.session import get_db
from app.schemas.delivery import DeliveryCreate, DeliveryOut, DeliveryUpdate
from app.schemas.ml import MlChargeGuardEvaluationOut
from app.services.ml_charge_guard import apply_charge_guard_to_delivery
from app.services.webhook_service import dispatch_bot_notifications

router = APIRouter(prefix="/deliveries", tags=["Deliveries"])

MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR)
DRIVER_ALLOWED_STATUSES = {
    DeliveryStatus.ACCEPTED,
    DeliveryStatus.IN_PROGRESS,
    DeliveryStatus.COMPLETED,
    DeliveryStatus.DELAYED,
}


def _validate_assignment_refs(
    db: Session,
    vehicle_id: Optional[int],
    driver_id: Optional[int],
) -> None:
    if vehicle_id is not None and db.get(Vehicle, vehicle_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Assigned vehicle {vehicle_id} not found.",
        )
    if driver_id is not None:
        driver = db.get(User, driver_id)
        if driver is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Assigned driver {driver_id} not found.",
            )
        if driver.role != UserRole.DRIVER:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"User {driver_id} does not have DRIVER role.",
            )


@router.get("", response_model=list[DeliveryOut], summary="List deliveries")
def list_deliveries(
    status_filter: Optional[DeliveryStatus] = None,
    priority: Optional[DeliveryPriority] = None,
    assigned_driver_id: Optional[int] = None,
    assigned_vehicle_id: Optional[int] = None,
    source_channel: Optional[SourceChannel] = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[DeliveryOut]:
    stmt = select(Delivery).order_by(Delivery.window_start.asc(), Delivery.id.asc())
    if status_filter is not None:
        stmt = stmt.where(Delivery.status == status_filter)
    if priority is not None:
        stmt = stmt.where(Delivery.priority == priority)
    if assigned_driver_id is not None:
        stmt = stmt.where(Delivery.assigned_driver_id == assigned_driver_id)
    if assigned_vehicle_id is not None:
        stmt = stmt.where(Delivery.assigned_vehicle_id == assigned_vehicle_id)
    if source_channel is not None:
        stmt = stmt.where(Delivery.source_channel == source_channel)
    deliveries = db.scalars(stmt).all()
    eval_rows = db.scalars(
        select(MlChargeEvaluation)
        .order_by(MlChargeEvaluation.id.desc())
    ).all()
    latest_eval_by_delivery: dict[int, MlChargeEvaluation] = {}
    for ev in eval_rows:
        if ev.delivery_id is not None and ev.delivery_id not in latest_eval_by_delivery:
            latest_eval_by_delivery[ev.delivery_id] = ev

    results: list[DeliveryOut] = []
    for d in deliveries:
        out = DeliveryOut.model_validate(d)
        ev = latest_eval_by_delivery.get(d.id)
        if ev is not None:
            out.ml_charge_assessment = MlChargeGuardEvaluationOut(
                id=ev.id,
                vehicle_id=ev.vehicle_id,
                delivery_id=ev.delivery_id,
                trigger_source=ev.trigger_source,
                should_delay=ev.should_delay,
                decision=ev.decision,
                delay_probability=ev.delay_probability,
                projected_arrival_soc_pct=ev.projected_arrival_soc_pct,
                estimated_trip_kwh=ev.estimated_trip_kwh,
                recommended_delay_min=ev.recommended_delay_min,
                reason_text=ev.reason_text,
                model_version=ev.model_version,
                is_estimated=ev.is_estimated,
                created_at=ev.created_at,
            )
        results.append(out)
    return results


@router.get("/{delivery_id}", response_model=DeliveryOut, summary="Get delivery by ID")
def get_delivery(
    delivery_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> DeliveryOut:
    delivery = db.get(Delivery, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delivery not found.")
    return DeliveryOut.model_validate(delivery)


@router.post(
    "",
    response_model=DeliveryOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new delivery order",
)
def create_delivery(
    payload: DeliveryCreate,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*MANAGER_ROLES)),
) -> DeliveryOut:
    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    raw_fields = payload.model_dump(
        exclude={"idempotency_key", "was_offline_queued", "device_timestamp"}
    )
    fingerprint = compute_request_fingerprint("POST /deliveries", raw_fields)

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        entity_id = (existing_sync.payload_json or {}).get("_entity_id")
        existing_delivery = db.get(Delivery, entity_id)
        if existing_delivery is not None:
            response.status_code = status.HTTP_200_OK
            response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
            return DeliveryOut.model_validate(existing_delivery)

    if db.scalar(select(Delivery).where(Delivery.order_code == payload.order_code.strip())) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Delivery with order_code '{payload.order_code}' already exists.",
        )

    _validate_assignment_refs(db, payload.assigned_vehicle_id, payload.assigned_driver_id)

    delivery = Delivery(
        order_code=payload.order_code.strip(),
        pickup_address=payload.pickup_address.strip(),
        pickup_lat=payload.pickup_lat,
        pickup_lng=payload.pickup_lng,
        drop_address=payload.drop_address.strip(),
        drop_lat=payload.drop_lat,
        drop_lng=payload.drop_lng,
        distance_km=payload.distance_km,
        est_duration_min=payload.est_duration_min,
        elevation_gain_m=payload.elevation_gain_m,
        payload_kg=payload.payload_kg,
        window_start=payload.window_start,
        window_end=payload.window_end,
        priority=payload.priority,
        status=payload.status,
        assigned_vehicle_id=payload.assigned_vehicle_id,
        assigned_driver_id=payload.assigned_driver_id,
        source_channel=payload.source_channel,
    )
    db.add(delivery)
    db.flush()

    assessment_dict: Optional[dict] = None
    if delivery.assigned_vehicle_id is not None and delivery.status not in (
        DeliveryStatus.COMPLETED,
        DeliveryStatus.CANCELLED,
    ):
        assigned_veh = db.get(Vehicle, delivery.assigned_vehicle_id)
        if assigned_veh is not None:
            decision, assessment_dict = apply_charge_guard_to_delivery(
                db,
                delivery=delivery,
                vehicle=assigned_veh,
                trigger_source="POST_DELIVERY",
            )
            response.headers["X-ML-Charge-Guard"] = decision.decision

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.DELIVERY_STATUS,
            fingerprint=fingerprint,
            payload=raw_fields,
            result_entity_type="delivery",
            result_entity_id=delivery.id,
            vehicle_id=delivery.assigned_vehicle_id,
            driver_id=delivery.assigned_driver_id or current_user.id,
            delivery_id=delivery.id,
            device_timestamp=payload.device_timestamp,
            was_offline_queued=payload.was_offline_queued,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    db.commit()
    db.refresh(delivery)
    out = DeliveryOut.model_validate(delivery)
    if assessment_dict is not None:
        out.ml_charge_assessment = MlChargeGuardEvaluationOut.model_validate(assessment_dict)
    return out


@router.patch(
    "/{delivery_id}",
    response_model=DeliveryOut,
    summary="Update delivery status or assignment (idempotent)",
)
def update_delivery(
    delivery_id: int,
    payload: DeliveryUpdate,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_or_bot),
) -> DeliveryOut:
    delivery = db.get(Delivery, delivery_id)
    if delivery is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delivery not found.")

    updates = payload.model_dump(
        exclude_unset=True,
        exclude={"idempotency_key", "was_offline_queued", "device_timestamp"},
    )

    if current_user.role == UserRole.DRIVER:
        if delivery.assigned_driver_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Drivers may only update deliveries assigned to them.",
            )
        if set(updates.keys()) - {"status"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Drivers may only update delivery status.",
            )
        if "status" in updates and updates["status"] not in DRIVER_ALLOWED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Drivers cannot transition delivery to '{updates['status']}'.",
            )
    elif current_user.role not in MANAGER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized.")

    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    fingerprint = compute_request_fingerprint(f"PATCH /deliveries/{delivery_id}", updates)

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
        return DeliveryOut.model_validate(delivery)

    new_vehicle_id = updates.get("assigned_vehicle_id", delivery.assigned_vehicle_id)
    new_driver_id = updates.get("assigned_driver_id", delivery.assigned_driver_id)
    _validate_assignment_refs(db, new_vehicle_id, new_driver_id)

    new_start = updates.get("window_start", delivery.window_start)
    new_end = updates.get("window_end", delivery.window_end)
    if new_end <= new_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="window_end must be strictly after window_start.",
        )

    previous_status = delivery.status
    for field, value in updates.items():
        setattr(delivery, field, value)

    assessment_dict: Optional[dict] = None
    should_check_charge = delivery.assigned_vehicle_id is not None and (
        "assigned_vehicle_id" in updates
        or "payload_kg" in updates
        or updates.get("status") in (
            DeliveryStatus.ASSIGNED,
            DeliveryStatus.ACCEPTED,
            DeliveryStatus.IN_PROGRESS,
        )
    )
    if should_check_charge and delivery.status not in (
        DeliveryStatus.COMPLETED,
        DeliveryStatus.CANCELLED,
    ):
        assigned_veh = db.get(Vehicle, delivery.assigned_vehicle_id)
        if assigned_veh is not None:
            decision, assessment_dict = apply_charge_guard_to_delivery(
                db,
                delivery=delivery,
                vehicle=assigned_veh,
                trigger_source="PATCH_DELIVERY",
            )
            response.headers["X-ML-Charge-Guard"] = decision.decision

    if (
        updates.get("status") == DeliveryStatus.DELAYED
        and previous_status != DeliveryStatus.DELAYED
        and not (assessment_dict and assessment_dict.get("should_delay"))
    ):
        delay_alert = Alert(
            severity=AlertSeverity.WARNING,
            message=f"Delivery {delivery.order_code} reported DELAYED by {current_user.name}.",
            vehicle_id=delivery.assigned_vehicle_id,
            delivery_id=delivery.id,
            timestamp=datetime.now(timezone.utc),
        )
        db.add(delay_alert)
        db.flush()
        dispatch_bot_notifications(
            db,
            message=delay_alert.message,
            event_type="DELIVERY_DELAY",
            alert_id=delay_alert.id,
            user=current_user if current_user.role == UserRole.DRIVER else delivery.assigned_driver,
            extra_payload={"delivery_id": delivery.id, "order_code": delivery.order_code},
            include_dashboard=True,
        )

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.DELIVERY_STATUS,
            fingerprint=fingerprint,
            payload=updates,
            result_entity_type="delivery",
            result_entity_id=delivery.id,
            vehicle_id=delivery.assigned_vehicle_id,
            driver_id=current_user.id if current_user.role == UserRole.DRIVER else delivery.assigned_driver_id,
            delivery_id=delivery.id,
            device_timestamp=payload.device_timestamp,
            was_offline_queued=payload.was_offline_queued,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    db.commit()
    db.refresh(delivery)
    out = DeliveryOut.model_validate(delivery)
    if assessment_dict is not None:
        out.ml_charge_assessment = MlChargeGuardEvaluationOut.model_validate(assessment_dict)
    return out
