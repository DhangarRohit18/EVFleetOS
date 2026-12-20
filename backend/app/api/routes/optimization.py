"""Optimization, dashboard summary, and route matrix API endpoints."""

from typing import Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.idempotency import (
    check_existing_idempotency,
    compute_request_fingerprint,
    record_sync_event,
    resolve_idempotency_key,
)
from app.core.security import get_current_user_or_bot, require_roles_or_bot
from app.db.enums import SyncEventType, UserRole
from app.db.models import ChargingStation, RouteMatrix, User, Vehicle
from app.db.session import get_db
from app.schemas.optimization import (
    DashboardSummaryOut,
    OptimizeRequest,
    OptimizeResponse,
    RouteMatrixQueryOut,
)
from app.services.energy_model import get_tariff_band_and_rate, haversine_km
from app.services.optimizer import (
    build_dashboard_summary,
    execute_and_persist_optimization,
)
from app.services.route_service import query_route_matrix

router = APIRouter(tags=["Optimization & Telemetry Summary"])

MANAGER_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR)


@router.post(
    "/optimize",
    response_model=OptimizeResponse,
    summary="Run Baseline vs. OR-Tools Energy & Degradation-Aware Optimization",
)
def run_optimization(
    response: Response,
    payload: OptimizeRequest = Body(default_factory=OptimizeRequest),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles_or_bot(*MANAGER_ROLES)),
) -> OptimizeResponse:
    idem_key = resolve_idempotency_key(x_idempotency_key, payload.idempotency_key)
    raw_fields = payload.model_dump(exclude={"idempotency_key"})
    fingerprint = compute_request_fingerprint("POST /optimize", raw_fields)

    existing_sync = check_existing_idempotency(db, idem_key, fingerprint)
    if existing_sync is not None:
        cached_response = (existing_sync.payload_json or {}).get("_cached_response")
        if cached_response is not None:
            response.headers["X-Idempotency-Status"] = "DUPLICATE_IGNORED"
            return OptimizeResponse.model_validate(cached_response)

    result = execute_and_persist_optimization(
        db, payload, triggered_by_user_id=current_user.id
    )

    if idem_key:
        record_sync_event(
            db,
            idempotency_key=idem_key,
            event_type=SyncEventType.DELIVERY_STATUS,
            fingerprint=fingerprint,
            payload={**raw_fields, "_cached_response": result.model_dump(mode="json")},
            result_entity_type="optimization_run",
            result_entity_id=result.optimization_run.id,
            driver_id=current_user.id,
        )
        db.commit()
        response.headers["X-Idempotency-Status"] = "APPLIED"

    return result


@router.get(
    "/dashboard/summary",
    response_model=DashboardSummaryOut,
    summary="Aggregated live KPIs, Baseline vs. Optimized delta, charger load slots, and alerts",
)
def get_dashboard_summary(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> DashboardSummaryOut:
    return build_dashboard_summary(db)


@router.get(
    "/route-matrix",
    response_model=RouteMatrixQueryOut,
    summary="Lookup cached route matrix or query OSRM/ORS with automatic fallback",
)
def get_route_matrix_entry(
    origin_id: Optional[str] = Query(default=None),
    dest_id: Optional[str] = Query(default=None),
    origin_lat: Optional[float] = Query(default=None, ge=-90, le=90),
    origin_lng: Optional[float] = Query(default=None, ge=-180, le=180),
    dest_lat: Optional[float] = Query(default=None, ge=-90, le=90),
    dest_lng: Optional[float] = Query(default=None, ge=-180, le=180),
    provider: str = Query(default="CACHE", pattern="^(CACHE|AUTO|OSRM|ORS)$"),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> RouteMatrixQueryOut:
    has_ids = bool(origin_id and dest_id)
    has_coords = None not in (origin_lat, origin_lng, dest_lat, dest_lng)
    if not has_ids and not has_coords:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide either (origin_id & dest_id) or all four coordinates (origin_lat, origin_lng, dest_lat, dest_lng).",
        )

    result = query_route_matrix(
        db,
        origin_id=origin_id,
        dest_id=dest_id,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
        dest_lat=dest_lat,
        dest_lng=dest_lng,
        provider=provider,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Route entry not found in DB cache and coordinates were not supplied for fallback.",
        )
    return result


@router.get(
    "/route-matrix/cached",
    response_model=list[RouteMatrixQueryOut],
    summary="List preloaded cached route matrix legs",
)
def list_cached_route_matrix(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> list[RouteMatrixQueryOut]:
    rows = db.scalars(select(RouteMatrix).order_by(RouteMatrix.id.asc()).limit(limit)).all()
    return [
        RouteMatrixQueryOut(
            origin_id=r.origin_id,
            dest_id=r.dest_id,
            distance_km=r.distance_km,
            duration_min=r.duration_min,
            elevation_gain_m=r.elevation_gain_m,
            polyline_json=r.polyline_json,
            source="DB_CACHE",
        )
        for r in rows
    ]


@router.get(
    "/nearby",
    summary="Find real-time nearby EVs and charging stations sorted by GPS distance & ETA",
)
def get_nearby_ev_resources(
    lat: float = Query(default=12.9352, ge=-90, le=90),
    lng: float = Query(default=77.6245, ge=-180, le=180),
    radius_km: float = Query(default=30.0, gt=0, le=200),
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user_or_bot),
) -> dict:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    vehicles = db.scalars(select(Vehicle)).all()
    stations = db.scalars(select(ChargingStation)).all()
    drivers = {u.id: u.name for u in db.scalars(select(User)).all()}

    nearby_vehicles = []
    for v in vehicles:
        if v.last_lat is None or v.last_lng is None:
            continue
        road_km = round(haversine_km(lat, lng, v.last_lat, v.last_lng) * 1.32, 2)
        if road_km > radius_km:
            continue
        eta_min = max(1, round((road_km / 24.0) * 60.0))
        usable_kwh = max(
            0.0, ((v.current_soc_pct - v.min_reserve_soc_pct) / 100.0) * v.battery_capacity_kwh
        )
        eff_wh_km = v.base_wh_per_km * (100.0 / max(v.soh_pct, 50.0))
        safe_range_km = round((usable_kwh * 1000.0) / max(eff_wh_km, 1.0), 1)
        nearby_vehicles.append(
            {
                "id": v.id,
                "reg_number": v.reg_number,
                "model": v.model,
                "status": v.status.value,
                "driver_name": drivers.get(v.assigned_driver_id, "Unassigned")
                if v.assigned_driver_id
                else "Unassigned",
                "current_soc_pct": round(v.current_soc_pct, 1),
                "soh_pct": round(v.soh_pct, 1),
                "safe_range_km": safe_range_km,
                "max_payload_kg": v.max_payload_kg,
                "lat": v.last_lat,
                "lng": v.last_lng,
                "distance_km": road_km,
                "eta_min": eta_min,
                "data_source": v.data_source.value,
                "sync_state": v.sync_state.value,
            }
        )
    nearby_vehicles.sort(key=lambda item: item["distance_km"])

    nearby_stations = []
    for s in stations:
        road_km = round(haversine_km(lat, lng, s.lat, s.lng) * 1.32, 2)
        eta_min = max(1, round((road_km / 26.0) * 60.0))
        band, rate = get_tariff_band_and_rate(s.tariff_schedule_json, now)
        nearby_stations.append(
            {
                "id": s.id,
                "name": s.name,
                "address": s.address,
                "lat": s.lat,
                "lng": s.lng,
                "charger_type": s.charger_type.value,
                "max_power_kw": s.max_power_kw,
                "available_ports": s.available_ports,
                "total_ports": s.total_ports,
                "status": s.status.value,
                "tariff_band": band,
                "rate_inr_per_kwh": rate,
                "distance_km": road_km,
                "eta_min": eta_min,
            }
        )
    nearby_stations.sort(key=lambda item: item["distance_km"])

    nearest_avail = next((v for v in nearby_vehicles if v["status"] == "AVAILABLE"), None)
    nearest_online_stn = next(
        (s for s in nearby_stations if s["status"] == "ONLINE" and s["available_ports"] > 0), None
    )

    return {
        "reference": {"lat": lat, "lng": lng, "radius_km": radius_km},
        "nearby_vehicles": nearby_vehicles[:limit],
        "nearby_stations": nearby_stations[:limit],
        "nearest_available_ev": nearest_avail,
        "nearest_online_station": nearest_online_stn,
        "is_estimated": True,
        "calculation_note": "Road-adjusted Haversine proximity (1.32x urban factor).",
    }
