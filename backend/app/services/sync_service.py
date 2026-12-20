"""Online QR scan processing, chronological offline batch sync, conflict detection, and SMS fallback."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import QrVerificationError, verify_qr_payload
from app.core.idempotency import (
    check_existing_idempotency,
    compute_request_fingerprint,
    record_sync_event,
)
from app.db.enums import (
    AlertSeverity,
    ChargingSessionStatus,
    ChargingStrategy,
    DataSource,
    DeliveryStatus,
    SyncEventType,
    SyncState,
    SyncStatus,
    UserRole,
    VehicleStatus,
)
from app.db.models import (
    Alert,
    ChargingSession,
    ChargingStation,
    Delivery,
    SyncEvent,
    User,
    Vehicle,
)
from app.schemas.qr_sync import (
    OfflineSyncBatchRequest,
    OfflineSyncBatchResponse,
    OfflineSyncEventItem,
    OfflineSyncEventResult,
    QrScanRequest,
    QrScanResponse,
    SmsFallbackRequest,
    SmsFallbackResponse,
)
from app.services.energy_model import get_tariff_band_and_rate
from app.services.ml_charge_guard import apply_charge_guard_to_delivery
from app.services.qr_service import resolve_station_ref, resolve_vehicle_ref
from app.services.webhook_service import dispatch_bot_notifications

logger = logging.getLogger(__name__)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_uuid4(raw: str) -> str:
    try:
        parsed = uuid.UUID(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"idempotency_key '{raw}' must be a valid UUIDv4.",
        ) from exc
    if parsed.version != 4:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"idempotency_key '{raw}' must be UUID version 4.",
        )
    return str(parsed)


def _serialize_vehicle(v: Vehicle) -> dict[str, Any]:
    return {
        "id": v.id,
        "reg_number": v.reg_number,
        "model": v.model,
        "status": v.status.value,
        "current_soc_pct": v.current_soc_pct,
        "assigned_driver_id": v.assigned_driver_id,
        "data_source": v.data_source.value,
        "sync_state": v.sync_state.value,
        "last_seen_at": v.last_seen_at.isoformat() if v.last_seen_at else None,
    }


def _serialize_station(s: ChargingStation) -> dict[str, Any]:
    return {
        "id": s.id,
        "name": s.name,
        "charger_type": s.charger_type.value,
        "total_ports": s.total_ports,
        "available_ports": s.available_ports,
        "max_power_kw": s.max_power_kw,
    }


def _resolve_target_vehicle_for_bay(
    db: Session,
    actor: User,
    explicit_vehicle_id: Optional[int],
    qr_payload: Optional[dict[str, Any]] = None,
) -> Vehicle:
    if explicit_vehicle_id is not None:
        veh = db.get(Vehicle, explicit_vehicle_id)
        if veh is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Vehicle {explicit_vehicle_id} not found.",
            )
        return veh

    if qr_payload and qr_payload.get("vehicle_id"):
        veh = db.get(Vehicle, int(qr_payload["vehicle_id"]))
        if veh is not None:
            return veh

    assigned = db.scalars(
        select(Vehicle).where(Vehicle.assigned_driver_id == actor.id).order_by(Vehicle.id.asc())
    ).all()
    if len(assigned) == 1:
        return assigned[0]

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="vehicle_id is required for bay check-in/check-out when actor does not have a single assigned vehicle.",
    )


def _apply_veh_handover(
    db: Session,
    *,
    verified_qr: dict[str, Any],
    actor: User,
    event_ts: datetime,
    soc_pct: Optional[float] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
) -> tuple[Vehicle, list[dict[str, Any]]]:
    veh_ref = str(verified_qr.get("reg") or verified_qr.get("id") or "")
    vehicle = resolve_vehicle_ref(db, str(verified_qr.get("id") or "")) or resolve_vehicle_ref(db, veh_ref)
    if vehicle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="QR vehicle not found.")

    if actor.role == UserRole.DRIVER:
        vehicle.assigned_driver_id = actor.id
    if soc_pct is not None:
        vehicle.current_soc_pct = soc_pct
        vehicle.data_source = DataSource.DEVICE
    if lat is not None:
        vehicle.last_lat = lat
    if lng is not None:
        vehicle.last_lng = lng
    vehicle.sync_state = SyncState.LIVE
    if vehicle.last_seen_at is None or _ensure_utc(vehicle.last_seen_at) <= event_ts:
        vehicle.last_seen_at = event_ts

    deliveries = db.scalars(
        select(Delivery)
        .where(
            Delivery.assigned_vehicle_id == vehicle.id,
            Delivery.status.in_(
                [DeliveryStatus.ASSIGNED, DeliveryStatus.ACCEPTED, DeliveryStatus.IN_PROGRESS]
            ),
        )
        .order_by(Delivery.window_start.asc())
    ).all()
    instructions: list[dict[str, Any]] = []
    ml_warnings: list[dict[str, Any]] = []
    for d in deliveries:
        decision, assessment = apply_charge_guard_to_delivery(
            db,
            delivery=d,
            vehicle=vehicle,
            trigger_source="QR_HANDOVER",
        )
        if decision.should_delay:
            ml_warnings.append(assessment)
        else:
            instructions.append(
                {
                    "delivery_id": d.id,
                    "order_code": d.order_code,
                    "status": d.status.value,
                    "priority": d.priority.value,
                    "pickup_address": d.pickup_address,
                    "drop_address": d.drop_address,
                    "payload_kg": d.payload_kg,
                    "window_end": d.window_end.isoformat(),
                }
            )
    return vehicle, instructions, ml_warnings


def _apply_bay_event(
    db: Session,
    *,
    verified_qr: dict[str, Any],
    action: SyncEventType,
    vehicle: Vehicle,
    event_ts: datetime,
    soc_pct: Optional[float] = None,
) -> tuple[ChargingStation, dict[str, Any]]:
    stn_ref = str(verified_qr.get("station_id") or "")
    port = int(verified_qr.get("port") or 1)
    station, resolved_port = resolve_station_ref(db, stn_ref, port_override=port)
    if station is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="QR charging station not found.")

    active_sess = db.scalar(
        select(ChargingSession)
        .where(
            ChargingSession.vehicle_id == vehicle.id,
            ChargingSession.station_id == station.id,
            ChargingSession.status == ChargingSessionStatus.ACTIVE,
        )
        .limit(1)
    )

    if action == SyncEventType.BAY_CHECKIN:
        if active_sess is None:
            if station.available_ports <= 0:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Station '{station.name}' has no available ports.",
                )
            station.available_ports = max(0, station.available_ports - 1)

            scheduled = db.scalar(
                select(ChargingSession)
                .where(
                    ChargingSession.vehicle_id == vehicle.id,
                    ChargingSession.station_id == station.id,
                    ChargingSession.status == ChargingSessionStatus.SCHEDULED,
                )
                .order_by(ChargingSession.start_time.asc())
                .limit(1)
            )
            if scheduled is not None:
                scheduled.status = ChargingSessionStatus.ACTIVE
                scheduled.port_no = resolved_port
                scheduled.data_source = DataSource.DEVICE
                active_sess = scheduled
            else:
                start_soc = soc_pct if soc_pct is not None else vehicle.current_soc_pct
                target_soc = max(start_soc, 80.0)
                planned_kwh = round(((target_soc - start_soc) / 100.0) * vehicle.battery_capacity_kwh, 2)
                band, rate = get_tariff_band_and_rate(station.tariff_schedule_json, event_ts)
                active_sess = ChargingSession(
                    vehicle_id=vehicle.id,
                    station_id=station.id,
                    port_no=resolved_port,
                    start_time=event_ts,
                    end_time=event_ts,
                    start_soc_pct=start_soc,
                    target_soc_pct=target_soc,
                    planned_kwh=planned_kwh,
                    estimated_cost_inr=round(planned_kwh * rate, 2),
                    charging_strategy=(
                        ChargingStrategy.OFF_PEAK_AC
                        if band == "OFF_PEAK"
                        else ChargingStrategy.PARTIAL_DC_TOPUP
                    ),
                    status=ChargingSessionStatus.ACTIVE,
                    data_source=DataSource.DEVICE,
                    is_estimated=True,
                )
                db.add(active_sess)

        vehicle.status = VehicleStatus.CHARGING
        vehicle.last_lat = station.lat
        vehicle.last_lng = station.lng
        if soc_pct is not None:
            vehicle.current_soc_pct = soc_pct
            vehicle.data_source = DataSource.DEVICE
        vehicle.sync_state = SyncState.LIVE
        if vehicle.last_seen_at is None or _ensure_utc(vehicle.last_seen_at) <= event_ts:
            vehicle.last_seen_at = event_ts

        band, rate = get_tariff_band_and_rate(station.tariff_schedule_json, event_ts)
        instructions = {
            "action": "BAY_CHECKIN",
            "station_id": station.id,
            "station_name": station.name,
            "port": resolved_port,
            "charger_type": station.charger_type.value,
            "max_kw": min(
                station.max_power_kw,
                vehicle.max_ac_kw if station.charger_type.value == "AC" else max(vehicle.max_dc_kw, vehicle.max_ac_kw),
            ),
            "target_soc_pct": active_sess.target_soc_pct,
            "active_tariff_band": band,
            "rate_inr_per_kwh": rate,
        }
        return station, instructions

    # BAY_CHECKOUT
    if active_sess is not None:
        active_sess.status = ChargingSessionStatus.COMPLETED
        active_sess.end_time = event_ts
        station.available_ports = min(station.total_ports, station.available_ports + 1)
    elif vehicle.status == VehicleStatus.CHARGING:
        station.available_ports = min(station.total_ports, station.available_ports + 1)

    vehicle.status = VehicleStatus.AVAILABLE
    if soc_pct is not None:
        vehicle.current_soc_pct = soc_pct
        vehicle.data_source = DataSource.DEVICE
    vehicle.sync_state = SyncState.LIVE
    if vehicle.last_seen_at is None or _ensure_utc(vehicle.last_seen_at) <= event_ts:
        vehicle.last_seen_at = event_ts

    instructions = {
        "action": "BAY_CHECKOUT",
        "station_id": station.id,
        "station_name": station.name,
        "port": resolved_port,
        "vehicle_status": vehicle.status.value,
        "current_soc_pct": vehicle.current_soc_pct,
    }
    return station, instructions


def process_qr_scan(
    db: Session,
    *,
    payload: QrScanRequest,
    actor: User,
    header_idempotency_key: Optional[str] = None,
) -> tuple[QrScanResponse, Optional[str]]:
    """Verify Ed25519 QR signature, enforce RBAC, apply state update idempotently."""
    try:
        verified = verify_qr_payload(payload.qr_payload)
    except QrVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    qr_type = str(verified.get("type", "")).upper()
    if qr_type not in ("VEH", "BAY"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported QR type '{qr_type}'.",
        )

    idem_key: Optional[str] = None
    raw_key = header_idempotency_key or payload.idempotency_key
    if raw_key:
        if header_idempotency_key and payload.idempotency_key and header_idempotency_key.strip() != payload.idempotency_key.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="X-Idempotency-Key header and body idempotency_key do not match.",
            )
        idem_key = _validate_uuid4(raw_key)

    fingerprint = compute_request_fingerprint(
        "POST /events/qr-scan",
        {
            "verified": verified,
            "action": payload.action.value if payload.action else None,
            "vehicle_id": payload.vehicle_id,
            "current_soc_pct": payload.current_soc_pct,
        },
    )
    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        cached = (existing_sync.payload_json or {}).get("_qr_scan_response")
        if cached:
            resp = QrScanResponse.model_validate(cached)
            resp.sync_status = SyncStatus.DUPLICATE_IGNORED
            return resp, "DUPLICATE_IGNORED"

    event_ts = _ensure_utc(payload.device_timestamp) if payload.device_timestamp else datetime.now(timezone.utc)

    if qr_type == "VEH":
        if payload.action and payload.action != SyncEventType.QR_HANDOVER:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Vehicle QR scans only support action QR_HANDOVER.",
            )
        event_type = SyncEventType.QR_HANDOVER
        vehicle, delivery_instructions, ml_warnings = _apply_veh_handover(
            db,
            verified_qr=verified,
            actor=actor,
            event_ts=event_ts,
            soc_pct=payload.current_soc_pct,
            lat=payload.lat,
            lng=payload.lng,
        )
        scan_resp = QrScanResponse(
            sync_status=SyncStatus.APPLIED,
            event_type=event_type,
            verified_payload=verified,
            vehicle=_serialize_vehicle(vehicle),
            delivery_instructions=delivery_instructions,
            ml_charge_warnings=ml_warnings,
            idempotency_key=idem_key,
        )
        veh_id = vehicle.id
    else:
        vehicle = _resolve_target_vehicle_for_bay(db, actor, payload.vehicle_id)
        if payload.action in (SyncEventType.BAY_CHECKIN, SyncEventType.BAY_CHECKOUT):
            event_type = payload.action
        elif payload.action is None:
            event_type = (
                SyncEventType.BAY_CHECKOUT
                if vehicle.status == VehicleStatus.CHARGING
                else SyncEventType.BAY_CHECKIN
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bay QR scans require action BAY_CHECKIN or BAY_CHECKOUT.",
            )
        station, charging_instructions = _apply_bay_event(
            db,
            verified_qr=verified,
            action=event_type,
            vehicle=vehicle,
            event_ts=event_ts,
            soc_pct=payload.current_soc_pct,
        )
        scan_resp = QrScanResponse(
            sync_status=SyncStatus.APPLIED,
            event_type=event_type,
            verified_payload=verified,
            vehicle=_serialize_vehicle(vehicle),
            station=_serialize_station(station),
            charging_instructions=charging_instructions,
            idempotency_key=idem_key,
        )
        veh_id = vehicle.id

    recorded_key = idem_key or str(uuid.uuid4())
    record_sync_event(
        db,
        idempotency_key=recorded_key,
        event_type=event_type,
        fingerprint=fingerprint,
        payload={
            "qr_payload": verified,
            "_qr_scan_response": scan_resp.model_dump(mode="json"),
        },
        result_entity_type="vehicle",
        result_entity_id=veh_id,
        vehicle_id=veh_id,
        driver_id=actor.id,
        device_timestamp=event_ts,
        was_offline_queued=False,
    )
    db.commit()
    return scan_resp, "APPLIED"


def process_offline_sync_batch(
    db: Session,
    *,
    batch: OfflineSyncBatchRequest,
    actor: User,
) -> OfflineSyncBatchResponse:
    """Process offline-queued Android events idempotently and chronologically with conflict handling."""
    # Pass 1: Validate all UUIDv4 keys and Ed25519 QR signatures upfront before applying state
    prepared: list[tuple[int, OfflineSyncEventItem, str, Optional[dict[str, Any]]]] = []
    for idx, item in enumerate(batch.events):
        norm_key = _validate_uuid4(item.idempotency_key)
        verified_qr: Optional[dict[str, Any]] = None
        if item.event_type in (
            SyncEventType.QR_HANDOVER,
            SyncEventType.BAY_CHECKIN,
            SyncEventType.BAY_CHECKOUT,
        ):
            raw_qr = item.payload_json.get("qr_payload", item.payload_json)
            try:
                verified_qr = verify_qr_payload(raw_qr)
            except QrVerificationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Event {norm_key} failed Ed25519 QR verification: {exc}",
                ) from exc
        prepared.append((idx, item, norm_key, verified_qr))

    # Chronological order by device_timestamp ascending (tie-break by submission order)
    prepared.sort(key=lambda tup: (_ensure_utc(tup[1].device_timestamp), tup[0]))

    results: list[OfflineSyncEventResult] = []
    applied_count = 0
    dup_count = 0
    conflict_count = 0
    notifications_queued = 0
    touched_vehicles: dict[int, datetime] = {}
    seen_keys_in_batch: set[str] = set()

    for _, item, norm_key, verified_qr in prepared:
        event_ts = _ensure_utc(item.device_timestamp)
        existing = (
            None
            if norm_key in seen_keys_in_batch
            else db.scalar(select(SyncEvent).where(SyncEvent.idempotency_key == norm_key))
        )
        if norm_key in seen_keys_in_batch or existing is not None:
            dup_count += 1
            logger.info("Offline sync event %s (%s): DUPLICATE_IGNORED", norm_key, item.event_type.value)
            results.append(
                OfflineSyncEventResult(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    device_timestamp=event_ts,
                    sync_status=SyncStatus.DUPLICATE_IGNORED,
                    detail="Duplicate idempotency_key ignored without re-applying.",
                )
            )
            continue
        seen_keys_in_batch.add(norm_key)

        acting_driver_id = (
            actor.id
            if actor.role == UserRole.DRIVER
            else (item.driver_id or actor.id)
        )

        # Evaluate domain application & conflict rules
        if item.event_type == SyncEventType.DELIVERY_STATUS:
            del_id = item.delivery_id or item.payload_json.get("delivery_id")
            delivery = db.get(Delivery, int(del_id)) if del_id is not None else None
            target_status_raw = item.payload_json.get("status")

            conflict_reason: Optional[str] = None
            if delivery is None:
                conflict_reason = f"Delivery {del_id} does not exist."
            elif (
                delivery.assigned_driver_id is not None
                and delivery.assigned_driver_id != acting_driver_id
            ):
                conflict_reason = (
                    f"Order {delivery.order_code} was reassigned to driver #{delivery.assigned_driver_id} "
                    f"while offline driver #{acting_driver_id} queued update."
                )
            elif delivery.status in (DeliveryStatus.CANCELLED, DeliveryStatus.COMPLETED) and target_status_raw in (
                DeliveryStatus.ACCEPTED.value,
                DeliveryStatus.IN_PROGRESS.value,
                DeliveryStatus.ASSIGNED.value,
            ):
                conflict_reason = (
                    f"Order {delivery.order_code} is already {delivery.status.value}; "
                    f"cannot revert to {target_status_raw}."
                )
            else:
                newer_sync = db.scalar(
                    select(SyncEvent).where(
                        SyncEvent.delivery_id == delivery.id,
                        SyncEvent.event_type == SyncEventType.DELIVERY_STATUS,
                        SyncEvent.sync_status == SyncStatus.APPLIED,
                        SyncEvent.device_timestamp > event_ts,
                    )
                )
                if newer_sync is not None:
                    conflict_reason = (
                        f"Newer delivery event ({newer_sync.device_timestamp.isoformat()}) "
                        f"already applied for {delivery.order_code}."
                    )

            if conflict_reason:
                alert = Alert(
                    severity=AlertSeverity.WARNING,
                    message=f"Offline sync CONFLICT: {conflict_reason}",
                    vehicle_id=item.vehicle_id,
                    delivery_id=delivery.id if delivery else None,
                    timestamp=datetime.now(timezone.utc),
                )
                db.add(alert)
                db.flush()
                db.add(
                    SyncEvent(
                        idempotency_key=norm_key,
                        event_type=item.event_type,
                        vehicle_id=item.vehicle_id,
                        driver_id=acting_driver_id,
                        delivery_id=delivery.id if delivery else None,
                        payload_json=item.payload_json,
                        device_timestamp=event_ts,
                        received_at=datetime.now(timezone.utc),
                        was_offline_queued=True,
                        sync_status=SyncStatus.CONFLICT,
                    )
                )
                logs = dispatch_bot_notifications(
                    db,
                    message=alert.message,
                    event_type="SYNC_CONFLICT",
                    alert_id=alert.id,
                    user=actor,
                    extra_payload={"delivery_id": delivery.id if delivery else None},
                )
                notifications_queued += len(logs)
                conflict_count += 1
                results.append(
                    OfflineSyncEventResult(
                        idempotency_key=norm_key,
                        event_type=item.event_type,
                        device_timestamp=event_ts,
                        sync_status=SyncStatus.CONFLICT,
                        detail=conflict_reason,
                        alert_id=alert.id,
                    )
                )
                continue

            # Valid chronological delivery update
            if target_status_raw:
                delivery.status = DeliveryStatus(target_status_raw)
            veh_id = item.vehicle_id or delivery.assigned_vehicle_id
            if veh_id:
                touched_vehicles[veh_id] = max(touched_vehicles.get(veh_id, event_ts), event_ts)
            db.add(
                SyncEvent(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    vehicle_id=veh_id,
                    driver_id=acting_driver_id,
                    delivery_id=delivery.id,
                    payload_json=item.payload_json,
                    device_timestamp=event_ts,
                    received_at=datetime.now(timezone.utc),
                    was_offline_queued=True,
                    sync_status=SyncStatus.APPLIED,
                )
            )
            logs = dispatch_bot_notifications(
                db,
                message=f"Offline sync: {delivery.order_code} updated to {delivery.status.value} by {actor.name}.",
                event_type="DELIVERY_STATUS",
                user=actor,
                extra_payload={"delivery_id": delivery.id, "order_code": delivery.order_code},
            )
            notifications_queued += len(logs)
            applied_count += 1
            results.append(
                OfflineSyncEventResult(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    device_timestamp=event_ts,
                    sync_status=SyncStatus.APPLIED,
                    detail=f"Updated {delivery.order_code} to {delivery.status.value}.",
                )
            )

        elif item.event_type == SyncEventType.SOC_UPDATE:
            veh_id = item.vehicle_id or item.payload_json.get("vehicle_id")
            vehicle = db.get(Vehicle, int(veh_id)) if veh_id is not None else None
            if vehicle is None:
                alert = Alert(
                    severity=AlertSeverity.WARNING,
                    message=f"Offline SOC_UPDATE conflict: unknown vehicle {veh_id}.",
                    timestamp=datetime.now(timezone.utc),
                )
                db.add(alert)
                db.flush()
                db.add(
                    SyncEvent(
                        idempotency_key=norm_key,
                        event_type=item.event_type,
                        driver_id=acting_driver_id,
                        payload_json=item.payload_json,
                        device_timestamp=event_ts,
                        received_at=datetime.now(timezone.utc),
                        was_offline_queued=True,
                        sync_status=SyncStatus.CONFLICT,
                    )
                )
                conflict_count += 1
                results.append(
                    OfflineSyncEventResult(
                        idempotency_key=norm_key,
                        event_type=item.event_type,
                        device_timestamp=event_ts,
                        sync_status=SyncStatus.CONFLICT,
                        detail=f"Vehicle {veh_id} not found.",
                        alert_id=alert.id,
                    )
                )
                continue

            newer_soc = db.scalar(
                select(SyncEvent).where(
                    SyncEvent.vehicle_id == vehicle.id,
                    SyncEvent.event_type == SyncEventType.SOC_UPDATE,
                    SyncEvent.sync_status == SyncStatus.APPLIED,
                    SyncEvent.device_timestamp > event_ts,
                )
            )
            if newer_soc is not None:
                conflict_reason = (
                    f"Stale offline SoC update for {vehicle.reg_number} "
                    f"({event_ts.isoformat()}) older than synced event ({newer_soc.device_timestamp.isoformat()})."
                )
                alert = Alert(
                    severity=AlertSeverity.WARNING,
                    message=f"Offline sync CONFLICT: {conflict_reason}",
                    vehicle_id=vehicle.id,
                    timestamp=datetime.now(timezone.utc),
                )
                db.add(alert)
                db.flush()
                db.add(
                    SyncEvent(
                        idempotency_key=norm_key,
                        event_type=item.event_type,
                        vehicle_id=vehicle.id,
                        driver_id=acting_driver_id,
                        payload_json=item.payload_json,
                        device_timestamp=event_ts,
                        received_at=datetime.now(timezone.utc),
                        was_offline_queued=True,
                        sync_status=SyncStatus.CONFLICT,
                    )
                )
                conflict_count += 1
                results.append(
                    OfflineSyncEventResult(
                        idempotency_key=norm_key,
                        event_type=item.event_type,
                        device_timestamp=event_ts,
                        sync_status=SyncStatus.CONFLICT,
                        detail=conflict_reason,
                        alert_id=alert.id,
                    )
                )
                continue

            if "current_soc_pct" in item.payload_json:
                vehicle.current_soc_pct = float(item.payload_json["current_soc_pct"])
            if "lat" in item.payload_json:
                vehicle.last_lat = float(item.payload_json["lat"])
            if "lng" in item.payload_json:
                vehicle.last_lng = float(item.payload_json["lng"])
            vehicle.data_source = DataSource.DEVICE
            touched_vehicles[vehicle.id] = max(touched_vehicles.get(vehicle.id, event_ts), event_ts)

            if vehicle.current_soc_pct < 20.0:
                low_alert = Alert(
                    severity=AlertSeverity.CRITICAL,
                    message=f"Low battery alert: {vehicle.reg_number} at {vehicle.current_soc_pct:.1f}% SoC (offline sync).",
                    vehicle_id=vehicle.id,
                    timestamp=datetime.now(timezone.utc),
                )
                db.add(low_alert)
                db.flush()
                logs = dispatch_bot_notifications(
                    db,
                    message=low_alert.message,
                    event_type="LOW_SOC",
                    alert_id=low_alert.id,
                    user=actor,
                    extra_payload={"vehicle_id": vehicle.id, "soc_pct": vehicle.current_soc_pct},
                    include_dashboard=True,
                )
                notifications_queued += len(logs)

            db.add(
                SyncEvent(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    vehicle_id=vehicle.id,
                    driver_id=acting_driver_id,
                    payload_json=item.payload_json,
                    device_timestamp=event_ts,
                    received_at=datetime.now(timezone.utc),
                    was_offline_queued=True,
                    sync_status=SyncStatus.APPLIED,
                )
            )
            applied_count += 1
            results.append(
                OfflineSyncEventResult(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    device_timestamp=event_ts,
                    sync_status=SyncStatus.APPLIED,
                    detail=f"Applied SoC telemetry ({vehicle.current_soc_pct}%) to {vehicle.reg_number}.",
                )
            )

        else:
            # Offline QR_HANDOVER / BAY_CHECKIN / BAY_CHECKOUT (already Ed25519 verified!)
            assert verified_qr is not None
            soc_val = item.payload_json.get("current_soc_pct")
            soc_float = float(soc_val) if soc_val is not None else None
            if item.event_type == SyncEventType.QR_HANDOVER:
                vehicle, _, ml_warns = _apply_veh_handover(
                    db,
                    verified_qr=verified_qr,
                    actor=actor,
                    event_ts=event_ts,
                    soc_pct=soc_float,
                )
                warn_suffix = (
                    f" ({len(ml_warns)} delivery/deliveries auto-DELAYED due to insufficient SoC)"
                    if ml_warns
                    else ""
                )
                detail_msg = f"Applied offline QR_HANDOVER on {vehicle.reg_number}{warn_suffix}."
            else:
                vehicle = _resolve_target_vehicle_for_bay(
                    db, actor, item.vehicle_id, qr_payload=item.payload_json
                )
                station, _ = _apply_bay_event(
                    db,
                    verified_qr=verified_qr,
                    action=item.event_type,
                    vehicle=vehicle,
                    event_ts=event_ts,
                    soc_pct=soc_float,
                )
                detail_msg = f"Applied offline {item.event_type.value} for {vehicle.reg_number} at {station.name}."

            touched_vehicles[vehicle.id] = max(touched_vehicles.get(vehicle.id, event_ts), event_ts)
            db.add(
                SyncEvent(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    vehicle_id=vehicle.id,
                    driver_id=acting_driver_id,
                    delivery_id=item.delivery_id,
                    payload_json=item.payload_json,
                    device_timestamp=event_ts,
                    received_at=datetime.now(timezone.utc),
                    was_offline_queued=True,
                    sync_status=SyncStatus.APPLIED,
                )
            )
            logs = dispatch_bot_notifications(
                db,
                message=detail_msg,
                event_type=item.event_type.value,
                user=actor,
                extra_payload={"vehicle_id": vehicle.id, "was_offline_queued": True},
            )
            notifications_queued += len(logs)
            applied_count += 1
            results.append(
                OfflineSyncEventResult(
                    idempotency_key=norm_key,
                    event_type=item.event_type,
                    device_timestamp=event_ts,
                    sync_status=SyncStatus.APPLIED,
                    detail=detail_msg,
                )
            )

    # Mark all synced vehicles LIVE with updated last_seen_at
    for veh_id, latest_ts in touched_vehicles.items():
        veh = db.get(Vehicle, veh_id)
        if veh is not None:
            veh.sync_state = SyncState.LIVE
            if veh.last_seen_at is None or _ensure_utc(veh.last_seen_at) <= latest_ts:
                veh.last_seen_at = latest_ts

    # Emit consolidated offline-reconnect highlight when driver flushes queued events
    if applied_count > 0:
        completed_highlights = [
            r.detail.replace("Updated ", "").rstrip(".")
            for r in results
            if r.sync_status == SyncStatus.APPLIED and r.event_type == SyncEventType.DELIVERY_STATUS
        ]
        suffix = f" — {', '.join(completed_highlights[:3])}" if completed_highlights else ""
        summary_msg = f"Synced {applied_count} offline action(s) from Driver {actor.name}{suffix}"
        logs = dispatch_bot_notifications(
            db,
            message=summary_msg,
            event_type="OFFLINE_SYNC_SUMMARY",
            user=actor,
            extra_payload={"applied_count": applied_count, "driver_id": actor.id},
            include_dashboard=True,
        )
        notifications_queued += len(logs)

    db.commit()

    return OfflineSyncBatchResponse(
        processed_count=len(results),
        applied_count=applied_count,
        duplicate_ignored_count=dup_count,
        conflict_count=conflict_count,
        notifications_queued=notifications_queued,
        results=results,
    )


def process_sms_fallback(
    db: Session,
    *,
    payload: SmsFallbackRequest,
) -> SmsFallbackResponse:
    """Parse compact SMS alert payloads like 'EVF|EV-01|SOC18|DEL-104|DELAY'."""
    parts = [p.strip() for p in payload.message.strip().split("|") if p.strip()]
    if len(parts) < 3 or parts[0].upper() != "EVF":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid SMS format. Expected 'EVF|<VEHICLE>|<SOCxx>|<DELIVERY>|<STATUS>'.",
        )

    idem_key = _validate_uuid4(payload.idempotency_key) if payload.idempotency_key else None
    if idem_key:
        existing = db.scalar(select(SyncEvent).where(SyncEvent.idempotency_key == idem_key))
        if existing is not None:
            cached = (existing.payload_json or {}).get("_sms_response")
            if cached:
                resp = SmsFallbackResponse.model_validate(cached)
                resp.sync_status = SyncStatus.DUPLICATE_IGNORED
                return resp

    veh_ref = parts[1]
    vehicle = resolve_vehicle_ref(db, veh_ref)
    soc_pct: Optional[float] = None
    delivery: Optional[Delivery] = None
    delivery_ref: Optional[str] = None
    flags: list[str] = []

    for token in parts[2:]:
        upper = token.upper()
        soc_match = re.fullmatch(r"SOC(\d+(?:\.\d+)?)", upper)
        if soc_match:
            soc_pct = max(0.0, min(100.0, float(soc_match.group(1))))
            continue
        del_match = re.fullmatch(r"(?:DEL|ORD)-(.+)", upper)
        if del_match or upper.startswith("ORD-"):
            delivery_ref = token
            delivery = db.scalar(select(Delivery).where(Delivery.order_code == token))
            if delivery is None and del_match and del_match.group(1).isdigit():
                delivery = db.get(Delivery, int(del_match.group(1)))
            continue
        flags.append(upper)

    now = datetime.now(timezone.utc)
    if vehicle is not None:
        if soc_pct is not None:
            vehicle.current_soc_pct = soc_pct
        vehicle.sync_state = SyncState.OFFLINE_CACHED
        vehicle.last_seen_at = now

    if delivery is not None and "DELAY" in flags and delivery.status not in (
        DeliveryStatus.COMPLETED,
        DeliveryStatus.CANCELLED,
    ):
        delivery.status = DeliveryStatus.DELAYED

    is_critical = (soc_pct is not None and soc_pct <= 20.0) or "DELAY" in flags or "SOS" in flags
    severity = AlertSeverity.CRITICAL if is_critical else AlertSeverity.WARNING
    flag_label = ", ".join(flags) if flags else "ALERT"
    soc_label = f"{soc_pct:.0f}% SoC" if soc_pct is not None else "unknown SoC"
    del_label = delivery.order_code if delivery else (delivery_ref or "N/A")
    veh_label = vehicle.reg_number if vehicle else veh_ref

    alert_msg = f"SMS Fallback [{flag_label}]: {veh_label} at {soc_label}, delivery {del_label} (sender: {payload.sender or 'gateway'})."
    alert = Alert(
        severity=severity,
        message=alert_msg,
        vehicle_id=vehicle.id if vehicle else None,
        delivery_id=delivery.id if delivery else None,
        timestamp=now,
    )
    db.add(alert)
    db.flush()

    logs = dispatch_bot_notifications(
        db,
        message=alert_msg,
        event_type="SMS_FALLBACK",
        alert_id=alert.id,
        extra_payload={"vehicle_ref": veh_label, "soc_pct": soc_pct, "flags": flags},
        include_dashboard=True,
    )
    db.flush()

    parsed_info = {
        "vehicle_ref": veh_ref,
        "vehicle_id": vehicle.id if vehicle else None,
        "soc_pct": soc_pct,
        "delivery_ref": delivery_ref,
        "delivery_id": delivery.id if delivery else None,
        "flags": flags,
    }
    resp = SmsFallbackResponse(
        parsed=parsed_info,
        alert_id=alert.id,
        severity=severity,
        notifications_queued=len(logs),
        sync_status=SyncStatus.APPLIED,
    )

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.SOC_UPDATE,
            fingerprint=compute_request_fingerprint("POST /webhooks/sms-fallback", {"message": payload.message}),
            payload={**parsed_info, "_sms_response": resp.model_dump(mode="json")},
            result_entity_type="alert",
            result_entity_id=alert.id,
            vehicle_id=vehicle.id if vehicle else None,
            delivery_id=delivery.id if delivery else None,
            was_offline_queued=True,
        )

    db.commit()
    return resp
