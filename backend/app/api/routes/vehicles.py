"""Vehicle CRUD and telemetry state endpoints."""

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
from app.core.security import get_current_user, get_current_user_or_bot, require_roles
from app.db.enums import AlertSeverity, DataSource, SyncEventType, SyncState, UserRole, VehicleStatus
from app.db.models import Alert, User, Vehicle
from app.db.session import get_db
from app.schemas.vehicle import TelemetryPingRequest, VehicleCreate, VehicleOut, VehicleUpdate
from app.services.webhook_service import dispatch_bot_notifications

router = APIRouter(prefix="/vehicles", tags=["Vehicles"])

MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR)


def _validate_driver_if_present(db: Session, driver_id: Optional[int]) -> None:
    if driver_id is None:
        return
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


@router.get("", response_model=list[VehicleOut], summary="List fleet vehicles")
def list_vehicles(
    status_filter: Optional[VehicleStatus] = None,
    data_source: Optional[DataSource] = None,
    assigned_driver_id: Optional[int] = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[VehicleOut]:
    stmt = select(Vehicle).order_by(Vehicle.id.asc())
    if status_filter is not None:
        stmt = stmt.where(Vehicle.status == status_filter)
    if data_source is not None:
        stmt = stmt.where(Vehicle.data_source == data_source)
    if assigned_driver_id is not None:
        stmt = stmt.where(Vehicle.assigned_driver_id == assigned_driver_id)
    vehicles = db.scalars(stmt).all()
    return [VehicleOut.model_validate(v) for v in vehicles]


@router.get("/{vehicle_id}", response_model=VehicleOut, summary="Get vehicle by ID")
def get_vehicle(
    vehicle_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> VehicleOut:
    vehicle = db.get(Vehicle, vehicle_id)
    if vehicle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vehicle not found.")
    return VehicleOut.model_validate(vehicle)


@router.post(
    "",
    response_model=VehicleOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new EV in the fleet",
)
def create_vehicle(
    payload: VehicleCreate,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*MANAGER_ROLES)),
) -> VehicleOut:
    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    raw_fields = payload.model_dump(
        exclude={"idempotency_key", "was_offline_queued", "device_timestamp"}
    )
    fingerprint = compute_request_fingerprint("POST /vehicles", raw_fields)

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        entity_id = (existing_sync.payload_json or {}).get("_entity_id")
        existing_vehicle = db.get(Vehicle, entity_id)
        if existing_vehicle is not None:
            response.status_code = status.HTTP_200_OK
            response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
            return VehicleOut.model_validate(existing_vehicle)

    duplicate_reg = db.scalar(select(Vehicle).where(Vehicle.reg_number == payload.reg_number.strip()))
    if duplicate_reg is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Vehicle with reg_number '{payload.reg_number}' already exists.",
        )

    _validate_driver_if_present(db, payload.assigned_driver_id)

    vehicle = Vehicle(
        reg_number=payload.reg_number.strip(),
        model=payload.model.strip(),
        battery_capacity_kwh=payload.battery_capacity_kwh,
        current_soc_pct=payload.current_soc_pct,
        soh_pct=payload.soh_pct,
        base_wh_per_km=payload.base_wh_per_km,
        min_reserve_soc_pct=payload.min_reserve_soc_pct,
        max_payload_kg=payload.max_payload_kg,
        max_ac_kw=payload.max_ac_kw,
        max_dc_kw=payload.max_dc_kw,
        status=payload.status,
        last_lat=payload.last_lat,
        last_lng=payload.last_lng,
        assigned_driver_id=payload.assigned_driver_id,
        last_seen_at=payload.last_seen_at or datetime.now(timezone.utc),
        data_source=payload.data_source,
        sync_state=payload.sync_state,
    )
    db.add(vehicle)
    db.flush()

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.SOC_UPDATE,
            fingerprint=fingerprint,
            payload=raw_fields,
            result_entity_type="vehicle",
            result_entity_id=vehicle.id,
            vehicle_id=vehicle.id,
            driver_id=current_user.id if current_user.role == UserRole.DRIVER else vehicle.assigned_driver_id,
            device_timestamp=payload.device_timestamp,
            was_offline_queued=payload.was_offline_queued,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    db.commit()
    db.refresh(vehicle)
    return VehicleOut.model_validate(vehicle)


@router.patch(
    "/{vehicle_id}",
    response_model=VehicleOut,
    summary="Update vehicle state, telemetry, or driver assignment (idempotent)",
)
def update_vehicle(
    vehicle_id: int,
    payload: VehicleUpdate,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_or_bot),
) -> VehicleOut:
    vehicle = db.get(Vehicle, vehicle_id)
    if vehicle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vehicle not found.")

    if current_user.role == UserRole.DRIVER:
        if vehicle.assigned_driver_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Drivers may only update their assigned vehicle.",
            )
        if payload.assigned_driver_id is not None and payload.assigned_driver_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Drivers cannot reassign vehicles.",
            )
    elif current_user.role not in MANAGER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized.")

    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    updates = payload.model_dump(
        exclude_unset=True,
        exclude={"idempotency_key", "was_offline_queued", "device_timestamp"},
    )
    fingerprint = compute_request_fingerprint(f"PATCH /vehicles/{vehicle_id}", updates)

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
        return VehicleOut.model_validate(vehicle)

    if "assigned_driver_id" in updates:
        _validate_driver_if_present(db, updates["assigned_driver_id"])

    for field, value in updates.items():
        setattr(vehicle, field, value)

    if (
        any(k in updates for k in ("current_soc_pct", "last_lat", "last_lng"))
        and "last_seen_at" not in updates
    ):
        vehicle.last_seen_at = datetime.now(timezone.utc)

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.SOC_UPDATE,
            fingerprint=fingerprint,
            payload=updates,
            result_entity_type="vehicle",
            result_entity_id=vehicle.id,
            vehicle_id=vehicle.id,
            driver_id=current_user.id if current_user.role == UserRole.DRIVER else vehicle.assigned_driver_id,
            device_timestamp=payload.device_timestamp,
            was_offline_queued=payload.was_offline_queued,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    if "current_soc_pct" in updates and vehicle.current_soc_pct <= 25.0:
        is_critical = vehicle.current_soc_pct < 20.0
        msg = (
            f"Low battery alert: {vehicle.reg_number} dropped to {vehicle.current_soc_pct:.1f}% SoC."
            if is_critical
            else (
                f"Low SoC warning: {vehicle.reg_number} at {vehicle.current_soc_pct:.1f}% SoC — "
                "check off-peak AC bay vs. partial DC top-up recommendation."
            )
        )
        al = Alert(
            severity=AlertSeverity.CRITICAL if is_critical else AlertSeverity.WARNING,
            message=msg,
            vehicle_id=vehicle.id,
            timestamp=datetime.now(timezone.utc),
        )
        db.add(al)
        db.flush()
        dispatch_bot_notifications(
            db,
            message=al.message,
            event_type="LOW_SOC" if is_critical else "LOW_SOC_WARNING",
            alert_id=al.id,
            extra_payload={"vehicle_id": vehicle.id, "soc_pct": vehicle.current_soc_pct},
            include_dashboard=True,
        )

    db.commit()
    db.refresh(vehicle)
    return VehicleOut.model_validate(vehicle)


@router.post(
    "/telemetry-ping",
    response_model=VehicleOut,
    summary="Push real-time GPS location (and optional SoC) from Android/device telemetry",
)
def telemetry_location_ping(
    payload: TelemetryPingRequest,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_or_bot),
) -> VehicleOut:
    vehicle: Optional[Vehicle] = None
    if payload.vehicle_id is not None:
        vehicle = db.get(Vehicle, payload.vehicle_id)
    elif current_user.role == UserRole.DRIVER:
        vehicle = db.scalar(
            select(Vehicle).where(Vehicle.assigned_driver_id == current_user.id)
        )

    if vehicle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target EV not found for telemetry ping.",
        )

    if current_user.role == UserRole.DRIVER and vehicle.assigned_driver_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Drivers may only send GPS pings for their assigned vehicle.",
        )

    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    raw = payload.model_dump(exclude={"idempotency_key"})
    fingerprint = compute_request_fingerprint(f"POST /vehicles/telemetry-ping:{vehicle.id}", raw)
    existing = check_existing_idempotency(db, idem_key, fingerprint)
    if existing is not None:
        response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
        return VehicleOut.model_validate(vehicle)

    vehicle.last_lat = payload.lat
    vehicle.last_lng = payload.lng
    vehicle.last_seen_at = datetime.now(timezone.utc)
    vehicle.sync_state = SyncState.LIVE
    vehicle.data_source = payload.data_source
    if payload.current_soc_pct is not None:
        vehicle.current_soc_pct = payload.current_soc_pct

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.SOC_UPDATE,
            fingerprint=fingerprint,
            payload={
                "lat": payload.lat,
                "lng": payload.lng,
                "current_soc_pct": vehicle.current_soc_pct,
                "gps_ping": True,
            },
            result_entity_type="vehicle",
            result_entity_id=vehicle.id,
            vehicle_id=vehicle.id,
            driver_id=current_user.id if current_user.role == UserRole.DRIVER else vehicle.assigned_driver_id,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    db.commit()
    db.refresh(vehicle)
    return VehicleOut.model_validate(vehicle)
