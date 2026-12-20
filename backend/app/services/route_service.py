"""Route matrix service with DB cache first and safe OSRM/ORS fallback."""

from __future__ import annotations

from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import RouteMatrix
from app.schemas.optimization import RouteMatrixQueryOut
from app.services.energy_model import estimate_road_leg


def _build_simple_polyline(lat1: float, lng1: float, lat2: float, lng2: float) -> list[list[float]]:
    mid_lat = round((lat1 + lat2) / 2.0, 6)
    mid_lng = round((lng1 + lng2) / 2.0, 6)
    return [[lat1, lng1], [mid_lat, mid_lng], [lat2, lng2]]


def _try_osrm(
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
) -> Optional[tuple[float, float, list[list[float]]]]:
    settings = get_settings()
    url = (
        f"{settings.osrm_base_url.rstrip('/')}/route/v1/driving/"
        f"{origin_lng},{origin_lat};{dest_lng},{dest_lat}?overview=simplified&geometries=geojson"
    )
    try:
        resp = httpx.get(url, timeout=2.5)
        if resp.status_code != 200:
            return None
        data = resp.json()
        routes = data.get("routes") or []
        if not routes:
            return None
        r0 = routes[0]
        dist_km = round(float(r0["distance"]) / 1000.0, 2)
        dur_min = round(float(r0["duration"]) / 60.0, 1)
        coords = r0.get("geometry", {}).get("coordinates") or []
        polyline = [[float(c[1]), float(c[0])] for c in coords] or _build_simple_polyline(
            origin_lat, origin_lng, dest_lat, dest_lng
        )
        return dist_km, dur_min, polyline
    except Exception:
        return None


def _try_openrouteservice(
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
) -> Optional[tuple[float, float, float, list[list[float]]]]:
    settings = get_settings()
    if not settings.ors_api_key:
        return None
    url = "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"
    headers = {"Authorization": settings.ors_api_key, "Content-Type": "application/json"}
    body = {"coordinates": [[origin_lng, origin_lat], [dest_lng, dest_lat]], "elevation": True}
    try:
        resp = httpx.post(url, json=body, headers=headers, timeout=3.0)
        if resp.status_code != 200:
            return None
        data = resp.json()
        features = data.get("features") or []
        if not features:
            return None
        feat = features[0]
        summary = feat.get("properties", {}).get("summary", {})
        dist_km = round(float(summary.get("distance", 0.0)) / 1000.0, 2)
        dur_min = round(float(summary.get("duration", 0.0)) / 60.0, 1)
        ascent = float(feat.get("properties", {}).get("ascent", 0.0))
        coords = feat.get("geometry", {}).get("coordinates") or []
        polyline = [[float(c[1]), float(c[0])] for c in coords] or _build_simple_polyline(
            origin_lat, origin_lng, dest_lat, dest_lng
        )
        return dist_km, dur_min, round(ascent, 1), polyline
    except Exception:
        return None


def query_route_matrix(
    db: Session,
    *,
    origin_id: Optional[str] = None,
    dest_id: Optional[str] = None,
    origin_lat: Optional[float] = None,
    origin_lng: Optional[float] = None,
    dest_lat: Optional[float] = None,
    dest_lng: Optional[float] = None,
    provider: str = "CACHE",
) -> Optional[RouteMatrixQueryOut]:
    """Resolve route metrics from DB cache first, optionally querying ORS/OSRM with safe fallback."""
    if origin_id and dest_id:
        cached = db.scalar(
            select(RouteMatrix).where(
                RouteMatrix.origin_id == origin_id,
                RouteMatrix.dest_id == dest_id,
            )
        )
        if cached is not None:
            return RouteMatrixQueryOut(
                origin_id=cached.origin_id,
                dest_id=cached.dest_id,
                distance_km=cached.distance_km,
                duration_min=cached.duration_min,
                elevation_gain_m=cached.elevation_gain_m,
                polyline_json=cached.polyline_json,
                source="DB_CACHE",
            )

    if None in (origin_lat, origin_lng, dest_lat, dest_lng):
        return None

    o_label = origin_id or f"{origin_lat:.4f},{origin_lng:.4f}"
    d_label = dest_id or f"{dest_lat:.4f},{dest_lng:.4f}"
    prov = provider.upper()

    if prov in ("AUTO", "ORS"):
        ors_res = _try_openrouteservice(origin_lat, origin_lng, dest_lat, dest_lng)
        if ors_res is not None:
            dist_km, dur_min, elev_m, poly = ors_res
            return RouteMatrixQueryOut(
                origin_id=o_label,
                dest_id=d_label,
                distance_km=dist_km,
                duration_min=dur_min,
                elevation_gain_m=elev_m,
                polyline_json=poly,
                source="ORS",
            )

    if prov in ("AUTO", "OSRM"):
        osrm_res = _try_osrm(origin_lat, origin_lng, dest_lat, dest_lng)
        if osrm_res is not None:
            dist_km, dur_min, poly = osrm_res
            est = estimate_road_leg(origin_lat, origin_lng, dest_lat, dest_lng)
            return RouteMatrixQueryOut(
                origin_id=o_label,
                dest_id=d_label,
                distance_km=dist_km,
                duration_min=dur_min,
                elevation_gain_m=est.elevation_gain_m,
                polyline_json=poly,
                source="OSRM",
            )

    est = estimate_road_leg(origin_lat, origin_lng, dest_lat, dest_lng)
    return RouteMatrixQueryOut(
        origin_id=o_label,
        dest_id=d_label,
        distance_km=est.distance_km,
        duration_min=est.duration_min,
        elevation_gain_m=est.elevation_gain_m,
        polyline_json=_build_simple_polyline(origin_lat, origin_lng, dest_lat, dest_lng),
        source="HAVERSINE_FALLBACK",
    )
