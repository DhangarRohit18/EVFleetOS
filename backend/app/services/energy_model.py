"""Physics-based EV trip energy, SoC, ToU tariff, and estimated degradation model."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.db.enums import ChargerType

IST_TZ = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True)
class TripEnergyEstimate:
    """Estimated energy consumption and arrival SoC for an EV trip leg."""

    estimated_kwh: float
    projected_arrival_soc_pct: float
    soc_drop_pct: float
    effective_wh_per_km: float
    is_estimated: bool = True


@dataclass(frozen=True)
class RouteLegMetrics:
    """Distance, travel time, and elevation gain between two coordinates."""

    distance_km: float
    duration_min: float
    elevation_gain_m: float
    source: str = "HAVERSINE_ESTIMATE"


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 coordinates."""
    earth_radius_km = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * earth_radius_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def estimate_road_leg(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    *,
    tortuosity_factor: float = 1.32,
    avg_speed_kmh: float = 24.0,
) -> RouteLegMetrics:
    """Estimate urban road distance, travel time, and elevation when matrix entry is absent."""
    crow = haversine_km(lat1, lng1, lat2, lng2)
    if crow < 0.05:
        return RouteLegMetrics(distance_km=0.0, duration_min=0.0, elevation_gain_m=0.0)
    road_km = round(max(0.5, crow * tortuosity_factor), 2)
    dur_min = round(max(2.0, (road_km / avg_speed_kmh) * 60.0), 1)
    elev_m = round(abs(lat2 - lat1) * 420.0 + abs(lng2 - lng1) * 260.0, 1)
    return RouteLegMetrics(distance_km=road_km, duration_min=dur_min, elevation_gain_m=elev_m)


def compute_trip_energy(
    *,
    distance_km: float,
    base_wh_per_km: float,
    battery_capacity_kwh: float,
    current_soc_pct: float,
    soh_pct: float,
    payload_kg: float,
    max_payload_kg: float,
    elevation_gain_m: float = 0.0,
    load_factor: float = 0.25,
    grade_factor: float = 1.8,
) -> TripEnergyEstimate:
    """Compute realistic EV trip kWh and arrival SoC adjusted by payload, grade, and SoH.

    Formula:
        kwh = distance_km * (
            base_wh_per_km * (1 + load_factor * payload_ratio)
            + grade_factor * (elevation_gain_m / max(distance_km, 1))
        ) / 1000
    Adjusted by (100 / soh_pct) so degraded packs experience higher effective draw/range loss.
    """
    if distance_km <= 0:
        return TripEnergyEstimate(
            estimated_kwh=0.0,
            projected_arrival_soc_pct=round(current_soc_pct, 2),
            soc_drop_pct=0.0,
            effective_wh_per_km=round(base_wh_per_km, 2),
        )

    payload_ratio = max(0.0, payload_kg / max(max_payload_kg, 1.0))
    grade_wh_per_km = grade_factor * (max(0.0, elevation_gain_m) / max(distance_km, 1.0))
    nominal_wh_per_km = base_wh_per_km * (1.0 + load_factor * payload_ratio) + grade_wh_per_km
    soh_factor = 100.0 / max(min(soh_pct, 100.0), 50.0)
    effective_wh_per_km = nominal_wh_per_km * soh_factor

    estimated_kwh = round((distance_km * effective_wh_per_km) / 1000.0, 3)
    soc_drop_pct = (estimated_kwh / max(battery_capacity_kwh, 0.1)) * 100.0
    arrival_soc_pct = round(current_soc_pct - soc_drop_pct, 2)

    return TripEnergyEstimate(
        estimated_kwh=estimated_kwh,
        projected_arrival_soc_pct=arrival_soc_pct,
        soc_drop_pct=round(soc_drop_pct, 2),
        effective_wh_per_km=round(effective_wh_per_km, 2),
    )


def compute_degradation_score(
    *,
    arrival_soc_pct: float,
    soh_pct: float,
    charge_kw: float = 0.0,
    battery_capacity_kwh: float = 20.0,
    charger_type: Optional[ChargerType] = None,
    target_soc_pct: float = 80.0,
    unnecessary_dc: bool = False,
    high_soc_dwell_hours: float = 0.0,
) -> float:
    """Estimate lithium-ion wear score (lower is healthier; model estimate, not measured).

    Penalizes:
    - Deep depth-of-discharge (< 20% arrival SoC, severe below 15%)
    - Fast DC charging C-rate stress, especially when off-peak AC suffices
    - Charging above 80% SoC (towards 100% CV stage) & long high-SoC dwell
    - Stress placed on already-degraded packs (lower SoH)
    """
    score = 0.35

    # 1. Deep DoD penalty
    if arrival_soc_pct < 20.0:
        depth = 20.0 - max(0.0, arrival_soc_pct)
        score += depth * 0.8 + (depth ** 1.5) * 0.35
    if arrival_soc_pct < 15.0:
        score += (15.0 - max(0.0, arrival_soc_pct)) * 1.2

    # 2. Charging C-rate & unnecessary DC penalty
    if charge_kw > 0.0:
        c_rate = charge_kw / max(battery_capacity_kwh, 1.0)
        if charger_type == ChargerType.DC:
            score += c_rate * 2.4
            if unnecessary_dc:
                score += 3.0
        else:
            score += c_rate * 0.35

        # 3. Charging to >80% SoC & high-SoC dwell penalty
        if target_soc_pct > 80.0:
            score += ((target_soc_pct - 80.0) / 20.0) * 3.5
        if high_soc_dwell_hours > 0.0:
            score += min(high_soc_dwell_hours, 12.0) * 0.45

    # 4. Pack SoH sensitivity multiplier
    soh_vulnerability = 1.0 + max(0.0, 100.0 - soh_pct) * 0.03
    return round(score * soh_vulnerability, 3)


def _parse_hhmm_minutes(hhmm: str) -> int:
    hours_s, mins_s = hhmm.strip().split(":")
    return int(hours_s) * 60 + int(mins_s)


def get_tariff_band_and_rate(
    tariff_schedule_json: dict[str, Any],
    at_dt: datetime,
    *,
    peak_tariff_multiplier: float = 1.0,
) -> tuple[str, float]:
    """Resolve ToU tariff band label and INR/kWh rate at a given timestamp (IST local time)."""
    aware_dt = at_dt if at_dt.tzinfo is not None else at_dt.replace(tzinfo=timezone.utc)
    local_dt = aware_dt.astimezone(IST_TZ)
    minute_of_day = local_dt.hour * 60 + local_dt.minute

    bands = tariff_schedule_json.get("bands", [])
    for band in bands:
        start_m = _parse_hhmm_minutes(band["start"])
        end_m = _parse_hhmm_minutes(band["end"])
        if start_m <= minute_of_day < end_m:
            label = str(band.get("label", "STANDARD"))
            rate = float(band["rate_inr_per_kwh"])
            if label.upper() == "PEAK":
                rate *= peak_tariff_multiplier
            return label, round(rate, 2)

    return "STANDARD", 8.0


def get_average_standard_rate(stations: list[Any], peak_tariff_multiplier: float = 1.0) -> float:
    """Compute fallback energy rate when valuing trip energy without a direct charging slot."""
    if not stations:
        return 8.5
    depot = next((s for s in stations if s.charger_type == ChargerType.AC), stations[0])
    bands = (depot.tariff_schedule_json or {}).get("bands", [])
    std_rates = [
        float(b["rate_inr_per_kwh"]) * (peak_tariff_multiplier if str(b.get("label", "")).upper() == "PEAK" else 1.0)
        for b in bands
    ]
    return round(sum(std_rates) / max(len(std_rates), 1), 2)
