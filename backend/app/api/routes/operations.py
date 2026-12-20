"""Dashboard operational feed endpoints: charging sessions, sync logs, alerts, notifications, and live WS."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import (
    decode_access_token,
    get_current_user_or_bot,
    require_roles_or_bot,
)
from app.db.enums import (
    ChargingSessionStatus,
    NotificationChannel,
    SyncStatus,
    UserRole,
)
from app.db.models import (
    Alert,
    ChargingSession,
    ChargingStation,
    Delivery,
    NotificationLog,
    SyncEvent,
    User,
    Vehicle,
)
from app.db.session import get_db

router = APIRouter(tags=["Operations Console"])

MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR)


@router.get("/charging-sessions", summary="List scheduled and active charging sessions")
def list_charging_sessions(
    status_filter: Optional[ChargingSessionStatus] = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[dict[str, Any]]:
    stmt = select(ChargingSession).order_by(ChargingSession.start_time.asc(), ChargingSession.id.asc())
    if status_filter is not None:
        stmt = stmt.where(ChargingSession.status == status_filter)
    sessions = db.scalars(stmt).all()
    vehicles = {v.id: v for v in db.scalars(select(Vehicle)).all()}
    stations = {s.id: s for s in db.scalars(select(ChargingStation)).all()}

    results: list[dict[str, Any]] = []
    for s in sessions:
        veh = vehicles.get(s.vehicle_id)
        stn = stations.get(s.station_id)
        dur_h = max((s.end_time - s.start_time).total_seconds() / 3600.0, 0.1)
        results.append(
            {
                "id": s.id,
                "vehicle_id": s.vehicle_id,
                "reg_number": veh.reg_number if veh else f"EV-{s.vehicle_id}",
                "vehicle_model": veh.model if veh else "",
                "station_id": s.station_id,
                "station_name": stn.name if stn else f"Station-{s.station_id}",
                "charger_type": stn.charger_type.value if stn else "AC",
                "site_grid_cap_kw": stn.site_grid_cap_kw if stn else 0.0,
                "port_no": s.port_no,
                "start_time": s.start_time,
                "end_time": s.end_time,
                "start_soc_pct": s.start_soc_pct,
                "target_soc_pct": s.target_soc_pct,
                "planned_kwh": s.planned_kwh,
                "estimated_kw": round(s.planned_kwh / dur_h, 2),
                "estimated_cost_inr": s.estimated_cost_inr,
                "charging_strategy": s.charging_strategy.value,
                "status": s.status.value,
                "data_source": s.data_source.value,
                "is_estimated": s.is_estimated,
            }
        )
    return results


@router.get("/sync/events", summary="List QR scan and offline sync audit log")
def list_sync_events(
    sync_status: Optional[SyncStatus] = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[dict[str, Any]]:
    stmt = select(SyncEvent).order_by(SyncEvent.received_at.desc(), SyncEvent.id.desc()).limit(limit)
    if sync_status is not None:
        stmt = stmt.where(SyncEvent.sync_status == sync_status)
    events = db.scalars(stmt).all()
    vehicles = {v.id: v for v in db.scalars(select(Vehicle)).all()}
    users = {u.id: u for u in db.scalars(select(User)).all()}
    deliveries = {d.id: d for d in db.scalars(select(Delivery)).all()}

    out: list[dict[str, Any]] = []
    for ev in events:
        veh = vehicles.get(ev.vehicle_id) if ev.vehicle_id else None
        drv = users.get(ev.driver_id) if ev.driver_id else None
        deliv = deliveries.get(ev.delivery_id) if ev.delivery_id else None
        out.append(
            {
                "id": ev.id,
                "idempotency_key": ev.idempotency_key,
                "event_type": ev.event_type.value,
                "vehicle_id": ev.vehicle_id,
                "reg_number": veh.reg_number if veh else None,
                "driver_id": ev.driver_id,
                "driver_name": drv.name if drv else None,
                "delivery_id": ev.delivery_id,
                "order_code": deliv.order_code if deliv else None,
                "payload_json": ev.payload_json,
                "device_timestamp": ev.device_timestamp,
                "received_at": ev.received_at,
                "was_offline_queued": ev.was_offline_queued,
                "delivery_mode": "DELAYED_OFFLINE_SYNC" if ev.was_offline_queued else "LIVE",
                "sync_status": ev.sync_status.value,
            }
        )
    return out


@router.get("/notifications", summary="List Telegram, WhatsApp, and Dashboard notification logs")
def list_notification_logs(
    channel: Optional[NotificationChannel] = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[dict[str, Any]]:
    stmt = (
        select(NotificationLog)
        .order_by(NotificationLog.timestamp.desc(), NotificationLog.id.desc())
        .limit(limit)
    )
    if channel is not None:
        stmt = stmt.where(NotificationLog.channel == channel)
    logs = db.scalars(stmt).all()
    users = {u.id: u for u in db.scalars(select(User)).all()}
    return [
        {
            "id": n.id,
            "alert_id": n.alert_id,
            "user_id": n.user_id,
            "user_name": users[n.user_id].name if n.user_id and n.user_id in users else None,
            "channel": n.channel.value,
            "recipient": n.recipient,
            "message": n.message,
            "delivery_status": n.delivery_status.value,
            "timestamp": n.timestamp,
        }
        for n in logs
    ]


@router.post("/alerts/{alert_id}/acknowledge", summary="Acknowledge a fleet or sync conflict alert")
def acknowledge_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles_or_bot(*MANAGER_ROLES)),
) -> dict[str, Any]:
    alert = db.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    alert.is_acknowledged = True
    db.commit()
    db.refresh(alert)
    return {
        "id": alert.id,
        "is_acknowledged": alert.is_acknowledged,
        "message": alert.message,
    }


@router.websocket("/ws/fleet")
async def fleet_live_ws(websocket: WebSocket, token: Optional[str] = Query(default=None)) -> None:
    """Lightweight WebSocket heartbeat pushing fleet refresh ticks to authorized dashboard clients."""
    if not token:
        await websocket.close(code=1008)
        return
    try:
        decode_access_token(token)
    except HTTPException:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    try:
        while True:
            await websocket.send_json(
                {
                    "type": "fleet_tick",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
            await asyncio.sleep(3.0)
    except WebSocketDisconnect:
        return
