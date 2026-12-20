"""Charging station and driver listing endpoints."""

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
    ChargerType,
    DeliveryStatus,
    StationStatus,
    SyncEventType,
    UserRole,
)
from app.db.models import ChargingStation, Delivery, User, Vehicle
from app.db.session import get_db
from app.schemas.station import DriverOut, StationCreate, StationOut

stations_router = APIRouter(prefix="/stations", tags=["Charging Stations"])
drivers_router = APIRouter(prefix="/drivers", tags=["Drivers"])

MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR)
ACTIVE_DELIVERY_STATUSES = (
    DeliveryStatus.ASSIGNED,
    DeliveryStatus.ACCEPTED,
    DeliveryStatus.IN_PROGRESS,
)


@stations_router.get("", response_model=list[StationOut], summary="List charging stations")
def list_stations(
    charger_type: Optional[ChargerType] = None,
    status_filter: Optional[StationStatus] = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[StationOut]:
    stmt = select(ChargingStation).order_by(ChargingStation.id.asc())
    if charger_type is not None:
        stmt = stmt.where(ChargingStation.charger_type == charger_type)
    if status_filter is not None:
        stmt = stmt.where(ChargingStation.status == status_filter)
    stations = db.scalars(stmt).all()
    return [StationOut.model_validate(s) for s in stations]


@stations_router.get("/{station_id}", response_model=StationOut, summary="Get station by ID")
def get_station(
    station_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> StationOut:
    station = db.get(ChargingStation, station_id)
    if station is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Charging station not found.")
    return StationOut.model_validate(station)


@stations_router.post(
    "",
    response_model=StationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register a charging station",
)
def create_station(
    payload: StationCreate,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(*MANAGER_ROLES)),
) -> StationOut:
    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    raw_fields = payload.model_dump(
        exclude={"idempotency_key", "was_offline_queued", "device_timestamp"}
    )
    fingerprint = compute_request_fingerprint("POST /stations", raw_fields)

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        entity_id = (existing_sync.payload_json or {}).get("_entity_id")
        existing_station = db.get(ChargingStation, entity_id)
        if existing_station is not None:
            response.status_code = status.HTTP_200_OK
            response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
            return StationOut.model_validate(existing_station)

    if db.scalar(select(ChargingStation).where(ChargingStation.name == payload.name.strip())) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Charging station '{payload.name}' already exists.",
        )

    station = ChargingStation(
        name=payload.name.strip(),
        address=payload.address.strip(),
        lat=payload.lat,
        lng=payload.lng,
        total_ports=payload.total_ports,
        available_ports=payload.available_ports,
        charger_type=payload.charger_type,
        max_power_kw=payload.max_power_kw,
        site_grid_cap_kw=payload.site_grid_cap_kw,
        tariff_schedule_json=payload.tariff_schedule_json,
        status=payload.status,
    )
    db.add(station)
    db.flush()

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.BAY_CHECKIN,
            fingerprint=fingerprint,
            payload=raw_fields,
            result_entity_type="station",
            result_entity_id=station.id,
            driver_id=current_user.id,
            device_timestamp=payload.device_timestamp,
            was_offline_queued=payload.was_offline_queued,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    db.commit()
    db.refresh(station)
    return StationOut.model_validate(station)


@drivers_router.get("", response_model=list[DriverOut], summary="List fleet drivers")
def list_drivers(
    active_only: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[DriverOut]:
    stmt = select(User).where(User.role == UserRole.DRIVER).order_by(User.id.asc())
    if active_only:
        stmt = stmt.where(User.is_active.is_(True))
    drivers = db.scalars(stmt).all()

    vehicles = db.scalars(select(Vehicle).where(Vehicle.assigned_driver_id.is_not(None))).all()
    vehicles_by_driver: dict[int, list[str]] = {}
    for vehicle in vehicles:
        if vehicle.assigned_driver_id is not None:
            vehicles_by_driver.setdefault(vehicle.assigned_driver_id, []).append(vehicle.reg_number)

    active_deliveries = db.scalars(
        select(Delivery).where(
            Delivery.assigned_driver_id.is_not(None),
            Delivery.status.in_(ACTIVE_DELIVERY_STATUSES),
        )
    ).all()
    delivery_counts: dict[int, int] = {}
    for delivery in active_deliveries:
        if delivery.assigned_driver_id is not None:
            delivery_counts[delivery.assigned_driver_id] = (
                delivery_counts.get(delivery.assigned_driver_id, 0) + 1
            )

    return [
        DriverOut(
            id=d.id,
            name=d.name,
            email=d.email,
            role=d.role,
            phone=d.phone,
            whatsapp_jid=d.whatsapp_jid,
            telegram_chat_id=d.telegram_chat_id,
            is_active=d.is_active,
            assigned_vehicle_regs=vehicles_by_driver.get(d.id, []),
            active_deliveries_count=delivery_counts.get(d.id, 0),
        )
        for d in drivers
    ]
