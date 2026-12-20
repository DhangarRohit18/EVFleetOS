"""Internal bot bridge endpoints, WhatsApp LID normalization, charger requests, and dashboard WA proxy."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import websockets
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.idempotency import (
    check_existing_idempotency,
    compute_request_fingerprint,
    record_sync_event,
    resolve_idempotency_key,
)
from app.core.security import (
    decode_access_token,
    get_current_user_or_bot,
    require_roles,
    verify_bot_api_key,
)
from app.db.enums import (
    AlertSeverity,
    ChargingSessionStatus,
    NotificationChannel,
    NotificationStatus,
    StationStatus,
    SyncEventType,
    UserRole,
)
from app.db.models import (
    Alert,
    ChargingSession,
    ChargingStation,
    NotificationLog,
    User,
    Vehicle,
    WhatsAppIdentityAlias,
)
from app.db.session import SessionLocal, get_db
from app.services.energy_model import get_tariff_band_and_rate, haversine_km
from app.services.webhook_service import dispatch_bot_notifications

router = APIRouter(prefix="/bot", tags=["Bot Bridge"])

MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR)


def _require_bot_key(is_bot: bool = Depends(verify_bot_api_key)) -> None:
    if not is_bot:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid X-Bot-Api-Key header required.",
        )


def normalize_wa_jid(raw: Optional[str]) -> Optional[str]:
    """Normalize a WhatsApp JID by stripping device IDs (`:device`) and normalizing domains."""
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "@" not in cleaned:
        digits = "".join(ch for ch in cleaned if ch.isdigit())
        return f"{digits}@s.whatsapp.net" if digits else None
    user_part, domain = cleaned.split("@", 1)
    base_user = user_part.split(":", 1)[0].strip()
    domain_lower = domain.strip().lower()
    if domain_lower in ("c.us", "hosted", "s.whatsapp.net"):
        domain_lower = "s.whatsapp.net"
    elif domain_lower in ("lid", "hosted.lid"):
        domain_lower = "lid"
    return f"{base_user}@{domain_lower}" if base_user else None


def _match_user_by_phone_digits(db: Session, digits: str) -> Optional[User]:
    if len(digits) < 7:
        return None
    tail = digits[-10:]
    users = db.scalars(select(User).where(User.is_active.is_(True))).all()
    for candidate in users:
        if candidate.phone:
            c_digits = "".join(ch for ch in candidate.phone if ch.isdigit())
            if c_digits and (c_digits.endswith(tail) or tail.endswith(c_digits[-10:])):
                return candidate
        if candidate.whatsapp_jid and not candidate.whatsapp_jid.endswith("@lid"):
            j_digits = "".join(ch for ch in candidate.whatsapp_jid.split("@", 1)[0] if ch.isdigit())
            if j_digits and (j_digits.endswith(tail) or tail.endswith(j_digits[-10:])):
                return candidate
    return None


class NotificationAckRequest(BaseModel):
    delivery_status: NotificationStatus
    recipient: Optional[str] = None


class NotificationLogCreateRequest(BaseModel):
    channel: NotificationChannel
    recipient: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1)
    delivery_status: NotificationStatus = NotificationStatus.SENT
    alert_id: Optional[int] = None
    user_id: Optional[int] = None


class BindWhatsAppLidRequest(BaseModel):
    lid_jid: str = Field(min_length=3, max_length=64)
    pn_jid: Optional[str] = Field(default=None, max_length=64)
    phone: Optional[str] = Field(default=None, max_length=32)


class ChargerRequestBody(BaseModel):
    vehicle_id: Optional[int] = None
    note: Optional[str] = Field(default=None, max_length=240)
    idempotency_key: Optional[str] = None


@router.get("/notifications/pending", summary="Fetch pending outbound notifications for a bot channel")
def list_pending_notifications(
    channel: NotificationChannel,
    limit: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(NotificationLog)
        .where(
            NotificationLog.channel == channel,
            NotificationLog.delivery_status == NotificationStatus.PENDING,
        )
        .order_by(NotificationLog.id.asc())
        .limit(limit)
    ).all()
    return [
        {
            "id": r.id,
            "alert_id": r.alert_id,
            "user_id": r.user_id,
            "channel": r.channel.value,
            "recipient": r.recipient,
            "message": r.message,
            "timestamp": r.timestamp.isoformat(),
        }
        for r in rows
    ]


@router.post("/notifications/{notification_id}/ack", summary="Acknowledge bot notification delivery status")
def ack_notification(
    notification_id: int,
    payload: NotificationAckRequest,
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> dict[str, Any]:
    row = db.get(NotificationLog, notification_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found.")
    row.delivery_status = payload.delivery_status
    if payload.recipient:
        row.recipient = payload.recipient
    db.commit()
    return {
        "id": row.id,
        "delivery_status": row.delivery_status.value,
        "recipient": row.recipient,
    }


@router.post("/notifications/log", summary="Record an outbound bot message in notification_logs")
def record_bot_notification(
    payload: NotificationLogCreateRequest,
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> dict[str, Any]:
    entry = NotificationLog(
        alert_id=payload.alert_id,
        user_id=payload.user_id,
        channel=payload.channel,
        recipient=payload.recipient,
        message=payload.message,
        delivery_status=payload.delivery_status,
        timestamp=datetime.now(timezone.utc),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return {"id": entry.id, "delivery_status": entry.delivery_status.value}


@router.get("/users/resolve", summary="Resolve driver/manager across WhatsApp PN JID, @lid, phone, or Telegram")
def resolve_bot_user(
    phone: Optional[str] = Query(default=None),
    whatsapp_jid: Optional[str] = Query(default=None),
    whatsapp_lid: Optional[str] = Query(default=None),
    telegram_chat_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> dict[str, Any]:
    user: Optional[User] = None
    norm_jid = normalize_wa_jid(whatsapp_jid)
    norm_lid = normalize_wa_jid(whatsapp_lid)

    # 1. Check alias bindings (supports both @lid privacy IDs and bound secondary @s.whatsapp.net numbers)
    for jid_candidate in (norm_lid, norm_jid):
        if jid_candidate:
            alias = db.scalar(
                select(WhatsAppIdentityAlias).where(WhatsAppIdentityAlias.lid_jid == jid_candidate)
            )
            if alias is not None:
                user = db.get(User, alias.user_id)
                if user is not None and not user.is_active:
                    user = None
            if user is not None:
                break

    # 2. Check exact or normalized @s.whatsapp.net JID
    if user is None and norm_jid and not norm_jid.endswith("@lid"):
        user = db.scalar(
            select(User).where(User.whatsapp_jid == norm_jid, User.is_active.is_(True))
        )
        if user is None:
            digits = "".join(ch for ch in norm_jid.split("@", 1)[0] if ch.isdigit())
            user = _match_user_by_phone_digits(db, digits)

    # 3. Check Telegram chat ID
    if user is None and telegram_chat_id:
        user = db.scalar(
            select(User).where(
                User.telegram_chat_id == telegram_chat_id.strip(),
                User.is_active.is_(True),
            )
        )

    # 4. Fallback to phone digits
    if user is None and phone:
        digits = "".join(ch for ch in phone if ch.isdigit())
        user = _match_user_by_phone_digits(db, digits)

    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not matched.")

    canonical_jid = user.whatsapp_jid
    if not canonical_jid and user.phone:
        p_digits = "".join(ch for ch in user.phone if ch.isdigit())
        if p_digits:
            canonical_jid = f"{p_digits}@s.whatsapp.net"

    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role.value,
        "phone": user.phone,
        "whatsapp_jid": user.whatsapp_jid,
        "canonical_whatsapp_jid": canonical_jid,
        "telegram_chat_id": user.telegram_chat_id,
    }


@router.get("/users/demo-driver", summary="Resolve default demo driver profile for interactive 1-on-1 WA demo testers")
def get_demo_driver_profile(
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> dict[str, Any]:
    settings = get_settings()
    if settings.app_env.lower() == "production":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Disabled in production.")
    driver = db.scalar(
        select(User).where(User.role == UserRole.DRIVER, User.is_active.is_(True)).order_by(User.id.asc())
    )
    if driver is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active demo driver found.")
    canonical_jid = driver.whatsapp_jid
    if not canonical_jid and driver.phone:
        digits = "".join(ch for ch in driver.phone if ch.isdigit())
        if digits:
            canonical_jid = f"{digits}@s.whatsapp.net"
    return {
        "id": driver.id,
        "name": driver.name,
        "email": driver.email,
        "role": driver.role.value,
        "phone": driver.phone,
        "whatsapp_jid": driver.whatsapp_jid,
        "canonical_whatsapp_jid": canonical_jid,
        "telegram_chat_id": driver.telegram_chat_id,
        "is_demo_guest": True,
    }


class RegisterOwnerRequest(BaseModel):
    pn_jid: str = Field(min_length=5, max_length=64)
    lid_jid: Optional[str] = Field(default=None, max_length=64)


class BindWhatsAppContactRequest(BaseModel):
    user_id: int
    target: str = Field(min_length=3, max_length=64)


@router.post("/whatsapp/register-owner", summary="Bind linked Baileys account owner to Manager for self-chat control")
def register_whatsapp_owner(
    payload: RegisterOwnerRequest,
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> dict[str, Any]:
    norm_pn = normalize_wa_jid(payload.pn_jid)
    norm_lid = normalize_wa_jid(payload.lid_jid) if payload.lid_jid else None
    if not norm_pn:
        raise HTTPException(status_code=422, detail="Invalid owner pn_jid.")

    digits = "".join(ch for ch in norm_pn.split("@", 1)[0] if ch.isdigit())
    user = _match_user_by_phone_digits(db, digits)
    if user is None:
        user = db.scalar(
            select(User).where(User.role == UserRole.MANAGER, User.is_active.is_(True)).order_by(User.id.asc())
        )
    if user is None:
        raise HTTPException(status_code=404, detail="No active Fleet Manager found.")

    canonical = user.whatsapp_jid or norm_pn
    for alias_key in [norm_pn, norm_lid]:
        if not alias_key:
            continue
        existing = db.scalar(select(WhatsAppIdentityAlias).where(WhatsAppIdentityAlias.lid_jid == alias_key))
        if existing is None:
            db.add(WhatsAppIdentityAlias(user_id=user.id, lid_jid=alias_key, canonical_jid=canonical))
        else:
            existing.user_id = user.id
            existing.canonical_jid = canonical
    db.commit()
    return {"user_id": user.id, "name": user.name, "role": user.role.value, "canonical_jid": canonical}


@router.post("/whatsapp/bind-contact", summary="Bind a real phone or @lid contact to a Fleet user & whitelist in gateway")
async def bind_whatsapp_contact(
    payload: BindWhatsAppContactRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*MANAGER_ROLES)),
) -> dict[str, Any]:
    user = db.get(User, payload.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=404, detail="Target fleet user not found.")

    norm_target = normalize_wa_jid(payload.target)
    if not norm_target:
        raise HTTPException(status_code=422, detail="Provide a valid phone (+91...) or WhatsApp JID.")

    canonical = user.whatsapp_jid or (norm_target if norm_target.endswith("@s.whatsapp.net") else None)
    if not canonical and user.phone:
        digits = "".join(c for c in user.phone if c.isdigit())
        if digits:
            canonical = f"{digits}@s.whatsapp.net"
    canonical = canonical or norm_target

    if norm_target.endswith("@s.whatsapp.net") and not user.whatsapp_jid:
        user.whatsapp_jid = norm_target

    existing = db.scalar(select(WhatsAppIdentityAlias).where(WhatsAppIdentityAlias.lid_jid == norm_target))
    if existing is None:
        db.add(WhatsAppIdentityAlias(user_id=user.id, lid_jid=norm_target, canonical_jid=canonical))
    else:
        existing.user_id = user.id
        existing.canonical_jid = canonical
    db.commit()

    settings = get_settings()
    base_url = settings.whatsapp_bot_url.rstrip("/")
    headers = {"X-Bot-Internal-Secret": settings.bot_internal_secret} if settings.bot_internal_secret else {}
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            await client.post(
                f"{base_url}/wa/allow-contact",
                json={"target": norm_target, "canonical_jid": canonical},
                headers=headers,
            )
    except Exception:
        pass

    return {
        "ok": True,
        "user_id": user.id,
        "user_name": user.name,
        "role": user.role.value,
        "bound_target": norm_target,
        "canonical_jid": canonical,
    }


@router.post("/whatsapp/bind-lid", summary="Bind a WhatsApp @lid identifier to a canonical fleet user")
def bind_whatsapp_lid(
    payload: BindWhatsAppLidRequest,
    db: Session = Depends(get_db),
    _: None = Depends(_require_bot_key),
) -> dict[str, Any]:
    norm_lid = normalize_wa_jid(payload.lid_jid)
    if not norm_lid or not norm_lid.endswith("@lid"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="lid_jid must be a valid @lid JID.",
        )

    norm_pn = normalize_wa_jid(payload.pn_jid)
    user: Optional[User] = None
    if norm_pn:
        user = db.scalar(select(User).where(User.whatsapp_jid == norm_pn, User.is_active.is_(True)))
        if user is None:
            user = _match_user_by_phone_digits(db, "".join(c for c in norm_pn.split("@", 1)[0] if c.isdigit()))
    if user is None and payload.phone:
        user = _match_user_by_phone_digits(db, "".join(c for c in payload.phone if c.isdigit()))

    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Canonical fleet user not found.")

    canonical_jid = user.whatsapp_jid or norm_pn or ""
    if not canonical_jid and user.phone:
        canonical_jid = f"{''.join(c for c in user.phone if c.isdigit())}@s.whatsapp.net"

    existing = db.scalar(
        select(WhatsAppIdentityAlias).where(WhatsAppIdentityAlias.lid_jid == norm_lid)
    )
    if existing is None:
        existing = WhatsAppIdentityAlias(
            user_id=user.id,
            lid_jid=norm_lid,
            canonical_jid=canonical_jid,
        )
        db.add(existing)
    else:
        existing.user_id = user.id
        existing.canonical_jid = canonical_jid
    db.commit()

    return {
        "user_id": user.id,
        "name": user.name,
        "lid_jid": norm_lid,
        "canonical_jid": canonical_jid,
    }


@router.post("/charger-request", summary="Recommend nearest/lowest-cost available charger for a driver/vehicle (idempotent)")
def request_charger(
    payload: ChargerRequestBody,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_or_bot),
) -> dict[str, Any]:
    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    raw_fields = payload.model_dump(exclude={"idempotency_key"})
    fingerprint = compute_request_fingerprint(
        f"POST /bot/charger-request/{current_user.id}",
        raw_fields,
    )

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        cached = (existing_sync.payload_json or {}).get("_cached_response")
        if cached is not None:
            response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
            return cached

    vehicle: Optional[Vehicle] = None
    if payload.vehicle_id is not None:
        vehicle = db.get(Vehicle, payload.vehicle_id)
        if vehicle is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vehicle not found.")
        if current_user.role == UserRole.DRIVER and vehicle.assigned_driver_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Drivers may only request chargers for their assigned vehicle.",
            )
    else:
        vehicle = db.scalar(
            select(Vehicle)
            .where(Vehicle.assigned_driver_id == current_user.id)
            .order_by(Vehicle.id.asc())
        )
        if vehicle is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No assigned vehicle found for your account.",
            )

    existing_session = db.scalar(
        select(ChargingSession)
        .where(
            ChargingSession.vehicle_id == vehicle.id,
            ChargingSession.status.in_([ChargingSessionStatus.ACTIVE, ChargingSessionStatus.SCHEDULED]),
        )
        .order_by(ChargingSession.start_time.asc())
    )

    now = datetime.now(timezone.utc)
    already_scheduled = False
    if existing_session is not None:
        station = db.get(ChargingStation, existing_session.station_id)
        assert station is not None
        band, rate = get_tariff_band_and_rate(station.tariff_schedule_json, existing_session.start_time)
        dist_km = round(
            haversine_km(vehicle.last_lat or station.lat, vehicle.last_lng or station.lng, station.lat, station.lng),
            2,
        )
        port_no = existing_session.port_no
        already_scheduled = True
        msg = (
            f"Active/scheduled slot for {vehicle.reg_number}: {station.name} Bay #{port_no} "
            f"({station.charger_type.value}, up to {station.max_power_kw:.1f} kW, "
            f"{band} INR {rate:.2f}/kWh, start {existing_session.start_time.strftime('%H:%M')} UTC, ~{dist_km} km away)."
        )
    else:
        stations = db.scalars(
            select(ChargingStation).where(
                ChargingStation.status == StationStatus.ONLINE,
                ChargingStation.available_ports > 0,
            )
        ).all()
        if not stations:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="No online charging stations with available bays found.",
            )

        def _score_station(st: ChargingStation) -> tuple[float, ChargingStation, str, float, float]:
            dist = haversine_km(
                vehicle.last_lat or st.lat,
                vehicle.last_lng or st.lng,
                st.lat,
                st.lng,
            )
            band_lbl, rate_val = get_tariff_band_and_rate(st.tariff_schedule_json, now)
            supports_dc = vehicle.max_dc_kw > 0
            type_penalty = 20.0 if (st.charger_type.value == "DC" and not supports_dc) else 0.0
            # Slightly prefer lower wear/lower tariff AC when above hard 18% reserve unless urgent DC helps
            strategy_penalty = 6.0 if (st.charger_type.value == "DC" and vehicle.current_soc_pct >= 20.0) else 0.0
            score = dist * 2.0 + rate_val + type_penalty + strategy_penalty
            return (score, st, band_lbl, rate_val, round(dist, 2))

        scored_stations = sorted((_score_station(s) for s in stations), key=lambda item: item[0])
        _, station, band, rate, dist_km = scored_stations[0]
        port_no = max(1, (station.total_ports - station.available_ports) + 1)

        ac_best = next((item for item in scored_stations if item[1].charger_type.value == "AC"), None)
        dc_best = next(
            (item for item in scored_stations if item[1].charger_type.value == "DC" and vehicle.max_dc_kw > 0),
            None,
        )
        alt_text = ""
        if ac_best and dc_best:
            if station.id == ac_best[1].id:
                alt_text = (
                    f" vs. Partial DC Top-Up: {dc_best[1].name} ({dc_best[1].max_power_kw:.0f} kW, "
                    f"{dc_best[2]} INR {dc_best[3]:.2f}/kWh, ~{dc_best[4]} km)"
                )
            else:
                alt_text = (
                    f" vs. Off-Peak/Depot AC: {ac_best[1].name} ({ac_best[1].max_power_kw:.0f} kW, "
                    f"{ac_best[2]} INR {ac_best[3]:.2f}/kWh, ~{ac_best[4]} km)"
                )

        strategy_lbl = "OFF_PEAK_AC" if station.charger_type.value == "AC" else "PARTIAL_DC_TOPUP"
        al = Alert(
            severity=AlertSeverity.INFO,
            message=(
                f"Driver {current_user.name} ({vehicle.reg_number}) charging advisory ({strategy_lbl}): "
                f"{station.name} Bay #{port_no} ({band} INR {rate:.2f}/kWh){alt_text}."
            ),
            vehicle_id=vehicle.id,
            timestamp=now,
        )
        db.add(al)
        db.flush()
        dispatch_bot_notifications(
            db,
            message=al.message,
            event_type="CHARGER_REQUEST",
            alert_id=al.id,
            user=current_user,
            include_dashboard=True,
        )
        msg = (
            f"Recommended ({strategy_lbl}) for {vehicle.reg_number} (SoC {vehicle.current_soc_pct:.0f}%): "
            f"{station.name} Bay #{port_no} ({station.charger_type.value} {station.max_power_kw:.1f} kW, "
            f"{band} INR {rate:.2f}/kWh, ~{dist_km} km, {station.available_ports}/{station.total_ports} free){alt_text}."
        )

    result = {
        "sync_status": "APPLIED",
        "idempotency_key": idem_key,
        "already_scheduled": already_scheduled,
        "vehicle_id": vehicle.id,
        "vehicle_reg": vehicle.reg_number,
        "station_id": station.id,
        "station_name": station.name,
        "charger_type": station.charger_type.value,
        "port_no": port_no,
        "max_power_kw": station.max_power_kw,
        "distance_km": dist_km,
        "tariff_band": band,
        "rate_inr_per_kwh": rate,
        "message": msg,
    }

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.BAY_CHECKIN,
            fingerprint=fingerprint,
            payload={**raw_fields, "_cached_response": result},
            result_entity_type="station",
            result_entity_id=station.id,
            vehicle_id=vehicle.id,
            driver_id=current_user.id,
        )
        response.headers["X-Idempotency-Status"] = "APPLIED"

    db.commit()
    return result


@router.get("/whatsapp/status", summary="Proxy WhatsApp gateway status & QR securely for authenticated dashboard users")
async def get_whatsapp_worker_status(
    _: User = Depends(require_roles(*MANAGER_ROLES)),
) -> dict[str, Any]:
    settings = get_settings()
    base_url = settings.whatsapp_bot_url.rstrip("/")
    headers: dict[str, str] = {}
    if settings.bot_internal_secret:
        headers["X-Bot-Internal-Secret"] = settings.bot_internal_secret
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base_url}/wa/status", headers=headers)
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        return {
            "status": "OFFLINE",
            "message": f"Cannot reach /whatsapp-bot worker at {base_url} ({exc}).",
        }


@router.post("/whatsapp/regenerate", summary="Force WhatsApp Baileys worker to issue a fresh login QR")
async def regenerate_whatsapp_qr(
    _: User = Depends(require_roles(*MANAGER_ROLES)),
) -> dict[str, Any]:
    settings = get_settings()
    base_url = settings.whatsapp_bot_url.rstrip("/")
    headers: dict[str, str] = {}
    if settings.bot_internal_secret:
        headers["X-Bot-Internal-Secret"] = settings.bot_internal_secret
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{base_url}/wa/regenerate", headers=headers)
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        return {
            "status": "OFFLINE",
            "message": f"Cannot regenerate WhatsApp QR at {base_url} ({exc}).",
        }


@router.websocket("/whatsapp/ws")
async def whatsapp_pairing_ws_proxy(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
) -> None:
    """JWT-authenticated WebSocket proxy streaming Baileys QR_READY/CONNECTED status from /whatsapp-bot."""
    if not token:
        await websocket.close(code=1008)
        return
    try:
        claims = decode_access_token(token)
        role_val = str(claims.get("role", ""))
        if role_val not in {r.value for r in MANAGER_ROLES}:
            await websocket.close(code=1008)
            return
    except HTTPException:
        await websocket.close(code=1008)
        return

    # Verify user still exists & active quickly
    with SessionLocal() as db:
        uid = int(claims.get("sub", 0))
        u = db.get(User, uid)
        if u is None or not u.is_active:
            await websocket.close(code=1008)
            return

    await websocket.accept()
    settings = get_settings()
    base_ws = settings.whatsapp_bot_url.rstrip("/").replace("https://", "wss://").replace("http://", "ws://")
    extra_headers: dict[str, str] = {}
    if settings.bot_internal_secret:
        extra_headers["X-Bot-Internal-Secret"] = settings.bot_internal_secret

    try:
        async with websockets.connect(f"{base_ws}/wa/ws", additional_headers=extra_headers) as upstream:
            async def _upstream_to_client() -> None:
                async for msg in upstream:
                    await websocket.send_text(msg if isinstance(msg, str) else msg.decode("utf-8"))

            async def _client_watch() -> None:
                while True:
                    await websocket.receive_text()

            t1 = asyncio.create_task(_upstream_to_client())
            t2 = asyncio.create_task(_client_watch())
            done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc and not isinstance(exc, WebSocketDisconnect):
                    raise exc
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.send_text(
                json.dumps(
                    {
                        "status": "OFFLINE",
                        "message": f"Cannot reach /whatsapp-bot worker WebSocket at {base_ws}/wa/ws ({exc}).",
                    }
                )
            )
            await websocket.close(code=1011)
        except Exception:
            pass
