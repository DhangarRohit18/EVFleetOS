"""EV FleetOS Optimization Engine: Naive Baseline vs. OR-Tools Energy/Degradation Optimizer."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import (
    AlertSeverity,
    ChargerType,
    ChargingSessionStatus,
    ChargingStrategy,
    DataSource,
    DeliveryPriority,
    DeliveryStatus,
    StationStatus,
    SyncState,
    UserRole,
    VehicleStatus,
)
from app.db.models import (
    Alert,
    Assignment,
    ChargingSession,
    ChargingStation,
    Delivery,
    OptimizationRun,
    RouteMatrix,
    User,
    Vehicle,
)
from app.schemas.optimization import (
    AlertOut,
    AssignmentOut,
    ChargerLoadSlot,
    ChargingSessionOut,
    ComparisonMetrics,
    DashboardSummaryOut,
    OptimizationDelta,
    OptimizationRunOut,
    OptimizeRequest,
    OptimizeResponse,
)
from app.services.energy_model import (
    IST_TZ,
    RouteLegMetrics,
    compute_degradation_score,
    compute_trip_energy,
    estimate_road_leg,
    get_average_standard_rate,
    get_tariff_band_and_rate,
)
from app.services.ml_charge_guard import DEFAULT_DELAY_THRESHOLD, build_feature_vector, get_or_train_model_bundle
from app.services.webhook_service import dispatch_bot_notifications

SLOT_MINUTES = 30
NUM_SLOTS = 48  # 24h horizon in 30-min buckets
PRIORITY_WEIGHT = {
    DeliveryPriority.LOW: 1,
    DeliveryPriority.NORMAL: 2,
    DeliveryPriority.URGENT: 5,
}


@dataclass
class PlannedAssignment:
    delivery: Delivery
    vehicle: Vehicle
    driver: Optional[User]
    estimated_kwh: float
    projected_arrival_soc_pct: float
    estimated_cost_inr: float
    degradation_score: float
    reason_text: str
    rejected_alternatives_json: list[dict[str, Any]]
    arrival_time: datetime
    is_urgent: bool = False


@dataclass
class PlannedChargeSession:
    vehicle: Vehicle
    station: ChargingStation
    port_no: int
    start_time: datetime
    end_time: datetime
    start_soc_pct: float
    target_soc_pct: float
    planned_kwh: float
    estimated_cost_inr: float
    charging_strategy: ChargingStrategy
    charge_kw: float


@dataclass
class SolverPlan:
    assignments: list[PlannedAssignment]
    unserved_deliveries: list[dict[str, Any]]
    charging_sessions: list[PlannedChargeSession]
    metrics: ComparisonMetrics
    solver_backend: str


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _lookup_leg(
    route_lookup: dict[tuple[str, str], RouteMatrix],
    origin_key: Optional[str],
    dest_key: Optional[str],
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
) -> RouteLegMetrics:
    if origin_key and dest_key and (origin_key, dest_key) in route_lookup:
        rm = route_lookup[(origin_key, dest_key)]
        return RouteLegMetrics(
            distance_km=rm.distance_km,
            duration_min=rm.duration_min,
            elevation_gain_m=rm.elevation_gain_m,
            source="DB_CACHE",
        )
    return estimate_road_leg(lat1, lng1, lat2, lng2)


def _resolve_weights(req: OptimizeRequest) -> dict[str, float]:
    settings = get_settings()
    w = req.weights
    return {
        "w1_energy_cost": w.w1_energy_cost if (w and w.w1_energy_cost is not None) else settings.opt_weight_energy_cost,
        "w2_degradation": w.w2_degradation if (w and w.w2_degradation is not None) else settings.opt_weight_degradation,
        "w3_peak_power": w.w3_peak_power if (w and w.w3_peak_power is not None) else settings.opt_weight_peak_power,
        "w4_late_penalty": w.w4_late_penalty if (w and w.w4_late_penalty is not None) else settings.opt_weight_late_penalty,
    }


def _evaluate_vehicle_for_delivery(
    *,
    vehicle: Vehicle,
    from_lat: float,
    from_lng: float,
    from_soc_pct: float,
    from_time: datetime,
    delivery: Delivery,
    route_lookup: dict[tuple[str, str], RouteMatrix],
    origin_key: Optional[str],
    load_factor: float,
    grade_factor: float,
    std_rate_inr: float,
) -> tuple[float, float, float, datetime, float]:
    """Compute deadhead + haul kWh, final SoC, arrival time, and base trip cost."""
    deadhead = _lookup_leg(
        route_lookup,
        origin_key,
        f"{delivery.order_code}_PICKUP",
        from_lat,
        from_lng,
        delivery.pickup_lat,
        delivery.pickup_lng,
    )
    deadhead_e = compute_trip_energy(
        distance_km=deadhead.distance_km,
        base_wh_per_km=vehicle.base_wh_per_km,
        battery_capacity_kwh=vehicle.battery_capacity_kwh,
        current_soc_pct=from_soc_pct,
        soh_pct=vehicle.soh_pct,
        payload_kg=0.0,
        max_payload_kg=vehicle.max_payload_kg,
        elevation_gain_m=deadhead.elevation_gain_m,
        load_factor=load_factor,
        grade_factor=grade_factor,
    )

    haul_e = compute_trip_energy(
        distance_km=delivery.distance_km,
        base_wh_per_km=vehicle.base_wh_per_km,
        battery_capacity_kwh=vehicle.battery_capacity_kwh,
        current_soc_pct=deadhead_e.projected_arrival_soc_pct,
        soh_pct=vehicle.soh_pct,
        payload_kg=delivery.payload_kg,
        max_payload_kg=vehicle.max_payload_kg,
        elevation_gain_m=delivery.elevation_gain_m,
        load_factor=load_factor,
        grade_factor=grade_factor,
    )

    total_kwh = round(deadhead_e.estimated_kwh + haul_e.estimated_kwh, 3)
    pickup_arrival = from_time + timedelta(minutes=deadhead.duration_min)
    service_start = max(pickup_arrival, _ensure_utc(delivery.window_start))
    drop_arrival = service_start + timedelta(minutes=delivery.est_duration_min)
    trip_cost_inr = round(total_kwh * std_rate_inr, 2)
    return (
        total_kwh,
        haul_e.projected_arrival_soc_pct,
        trip_cost_inr,
        drop_arrival,
        deadhead.duration_min + delivery.est_duration_min,
    )


def _charge_energy_cost(
    station: ChargingStation,
    start_time: datetime,
    duration_min: float,
    planned_kwh: float,
    peak_tariff_multiplier: float,
) -> float:
    """Integrate ToU tariff across charging duration in 15-min slices."""
    if planned_kwh <= 0 or duration_min <= 0:
        return 0.0
    slices = max(1, int(round(duration_min / 15.0)))
    kwh_per_slice = planned_kwh / slices
    total_cost = 0.0
    for idx in range(slices):
        sample_dt = start_time + timedelta(minutes=(idx + 0.5) * (duration_min / slices))
        _, rate = get_tariff_band_and_rate(
            station.tariff_schedule_json,
            sample_dt,
            peak_tariff_multiplier=peak_tariff_multiplier,
        )
        total_cost += kwh_per_slice * rate
    return round(total_cost, 2)


def run_baseline(
    *,
    vehicles: list[Vehicle],
    free_drivers: list[User],
    deliveries: list[Delivery],
    stations: list[ChargingStation],
    existing_active_sessions: list[ChargingSession] | None = None,
    route_lookup: dict[tuple[str, str], RouteMatrix],
    ref_time: datetime,
    peak_tariff_multiplier: float,
    load_factor: float,
    grade_factor: float,
) -> ComparisonMetrics:
    """Simulate naive greedy nearest-EV dispatch + immediate 100% DC charging below 40% SoC."""
    eligible_vehicles = [
        v for v in vehicles if v.status == VehicleStatus.AVAILABLE
    ]
    if not eligible_vehicles or not free_drivers:
        return ComparisonMetrics(
            total_kwh=0.0,
            cost_inr=0.0,
            peak_kw=0.0,
            missed_windows=len(deliveries),
            degradation_score=0.0,
        )

    # Pair available drivers up to available count
    driver_cap = len(free_drivers)
    v_state: dict[int, dict[str, Any]] = {}
    for v in eligible_vehicles:
        v_state[v.id] = {
            "soc": v.current_soc_pct,
            "lat": v.last_lat if v.last_lat is not None else 12.9352,
            "lng": v.last_lng if v.last_lng is not None else 77.6245,
            "time": ref_time,
            "used": False,
        }

    # Fastest DC charger (or fastest overall) for greedy ASAP 100% charging
    dc_stations = sorted(
        [s for s in stations if s.charger_type == ChargerType.DC and s.available_ports > 0],
        key=lambda s: s.max_power_kw,
        reverse=True,
    )
    fallback_stations = sorted(
        [s for s in stations if s.available_ports > 0],
        key=lambda s: s.max_power_kw,
        reverse=True,
    )

    std_rate = get_average_standard_rate(stations, peak_tariff_multiplier)
    _, immediate_std_rate = (
        get_tariff_band_and_rate(
            stations[0].tariff_schedule_json, ref_time, peak_tariff_multiplier=peak_tariff_multiplier
        )
        if stations
        else ("STANDARD", std_rate)
    )
    shift_kwh = 0.0
    shift_cost_inr = 0.0
    missed_windows = 0
    total_deg = 0.0
    slot_kw = [0.0 for _ in range(NUM_SLOTS)]
    station_map = {s.id: s for s in stations}
    for sess in existing_active_sessions or []:
        stn = station_map.get(sess.station_id)
        if stn is None:
            continue
        start_dt = _ensure_utc(sess.start_time)
        end_dt = _ensure_utc(sess.end_time)
        start_s = max(0, int((start_dt - ref_time).total_seconds() // (SLOT_MINUTES * 60)))
        end_s = min(NUM_SLOTS, int(((end_dt - ref_time).total_seconds() + SLOT_MINUTES * 60 - 1) // (SLOT_MINUTES * 60)))
        dur_h = max((end_dt - start_dt).total_seconds() / 3600.0, 0.25)
        active_kw = min(stn.max_power_kw, round(sess.planned_kwh / dur_h, 2))
        for t in range(start_s, max(start_s + 1, end_s)):
            if 0 <= t < NUM_SLOTS:
                slot_kw[t] += active_kw
    active_vehicle_ids: set[int] = set()
    veh_dc_rate: dict[int, float] = {}
    veh_trip_kwh: dict[int, float] = {}
    veh_charge_extras_kwh: dict[int, float] = {}
    veh_charge_extras_cost: dict[int, float] = {}

    def _trigger_greedy_dc_to_100(veh: Vehicle, st: dict[str, Any]) -> None:
        nonlocal total_deg
        pool = dc_stations if veh.max_dc_kw > 0 and dc_stations else fallback_stations
        if not pool:
            return
        stn = pool[0]
        charge_kw = (
            min(veh.max_dc_kw, stn.max_power_kw)
            if stn.charger_type == ChargerType.DC and veh.max_dc_kw > 0
            else min(max(veh.max_ac_kw, 3.3), stn.max_power_kw)
        )
        charge_kw = max(charge_kw, 3.0)
        detour = estimate_road_leg(st["lat"], st["lng"], stn.lat, stn.lng)
        detour_e = compute_trip_energy(
            distance_km=detour.distance_km,
            base_wh_per_km=veh.base_wh_per_km,
            battery_capacity_kwh=veh.battery_capacity_kwh,
            current_soc_pct=st["soc"],
            soh_pct=veh.soh_pct,
            payload_kg=0.0,
            max_payload_kg=veh.max_payload_kg,
            elevation_gain_m=detour.elevation_gain_m,
            load_factor=load_factor,
            grade_factor=grade_factor,
        )
        soc_at_charger = max(1.0, detour_e.projected_arrival_soc_pct)
        need_kwh = max(0.0, ((100.0 - soc_at_charger) / 100.0) * veh.battery_capacity_kwh)
        charge_min = (need_kwh / charge_kw) * 60.0
        charge_start = st["time"] + timedelta(minutes=detour.duration_min)
        cost = _charge_energy_cost(stn, charge_start, charge_min, need_kwh, peak_tariff_multiplier)
        eff_rate = cost / max(need_kwh, 0.01)
        veh_dc_rate[veh.id] = eff_rate

        # Count detour + pre-existing <40% deficit + greedy 80->100% CV overcharge (never double-counting trip kWh)
        pre_deficit_kwh = max(0.0, ((40.0 - st["soc"]) / 100.0) * veh.battery_capacity_kwh) if veh.id not in veh_trip_kwh else 0.0
        overcharge_kwh = max(0.0, ((100.0 - max(80.0, soc_at_charger)) / 100.0) * veh.battery_capacity_kwh)
        extra_kwh = detour_e.estimated_kwh + pre_deficit_kwh + overcharge_kwh
        veh_charge_extras_kwh[veh.id] = veh_charge_extras_kwh.get(veh.id, 0.0) + extra_kwh
        veh_charge_extras_cost[veh.id] = veh_charge_extras_cost.get(veh.id, 0.0) + extra_kwh * eff_rate

        total_deg += compute_degradation_score(
            arrival_soc_pct=soc_at_charger,
            soh_pct=veh.soh_pct,
            charge_kw=charge_kw,
            battery_capacity_kwh=veh.battery_capacity_kwh,
            charger_type=stn.charger_type,
            target_soc_pct=100.0,
            unnecessary_dc=(stn.charger_type == ChargerType.DC),
            high_soc_dwell_hours=3.5,
        )

        # Record un-throttled simultaneous slot kW
        start_slot = max(0, int((charge_start - ref_time).total_seconds() // (SLOT_MINUTES * 60)))
        slots_n = max(1, int((charge_min + SLOT_MINUTES - 1) // SLOT_MINUTES))
        for s_idx in range(start_slot, min(NUM_SLOTS, start_slot + slots_n)):
            slot_kw[s_idx] += charge_kw

        st["soc"] = 100.0
        st["lat"] = stn.lat
        st["lng"] = stn.lng
        st["time"] = charge_start + timedelta(minutes=charge_min)

    # Greedy nearest-EV assignment ignoring wear & off-peak tariffs
    for deliv in sorted(deliveries, key=lambda d: d.id):
        candidates = [
            v for v in eligible_vehicles
            if v.max_payload_kg >= deliv.payload_kg
            and (v.id in active_vehicle_ids or len(active_vehicle_ids) < driver_cap)
        ]
        if not candidates:
            missed_windows += 1
            continue

        # Nearest to pickup regardless of SoC / SoH
        chosen = min(
            candidates,
            key=lambda v: estimate_road_leg(
                v_state[v.id]["lat"],
                v_state[v.id]["lng"],
                deliv.pickup_lat,
                deliv.pickup_lng,
            ).distance_km,
        )
        active_vehicle_ids.add(chosen.id)
        st = v_state[chosen.id]

        # Greedy rule: if SoC < 40%, immediately plug into fastest DC to 100% ASAP
        if st["soc"] < 40.0:
            _trigger_greedy_dc_to_100(chosen, st)

        trip_kwh, arr_soc, _, arr_time, _ = _evaluate_vehicle_for_delivery(
            vehicle=chosen,
            from_lat=st["lat"],
            from_lng=st["lng"],
            from_soc_pct=st["soc"],
            from_time=st["time"],
            delivery=deliv,
            route_lookup=route_lookup,
            origin_key=None,
            load_factor=load_factor,
            grade_factor=grade_factor,
            std_rate_inr=std_rate,
        )

        veh_trip_kwh[chosen.id] = veh_trip_kwh.get(chosen.id, 0.0) + trip_kwh
        total_deg += compute_degradation_score(
            arrival_soc_pct=max(0.0, arr_soc),
            soh_pct=chosen.soh_pct,
        )

        if arr_time > _ensure_utc(deliv.window_end) or arr_soc < 0.0:
            missed_windows += 1

        st["soc"] = max(0.0, arr_soc)
        st["lat"] = deliv.drop_lat
        st["lng"] = deliv.drop_lng
        st["time"] = arr_time

        if st["soc"] < 40.0:
            _trigger_greedy_dc_to_100(chosen, st)

    # Also capture any idle vehicles starting < 40% plugging into DC to 100% ASAP
    for veh in eligible_vehicles:
        st = v_state[veh.id]
        if veh.id not in active_vehicle_ids and st["soc"] < 40.0:
            _trigger_greedy_dc_to_100(veh, st)

    for veh in eligible_vehicles:
        t_kwh = veh_trip_kwh.get(veh.id, 0.0)
        rate = veh_dc_rate.get(veh.id, immediate_std_rate)
        extra_kwh = veh_charge_extras_kwh.get(veh.id, 0.0)
        extra_cost = veh_charge_extras_cost.get(veh.id, 0.0)
        shift_kwh += t_kwh + extra_kwh
        shift_cost_inr += t_kwh * rate + extra_cost

    return ComparisonMetrics(
        total_kwh=round(shift_kwh, 2),
        cost_inr=round(shift_cost_inr, 2),
        peak_kw=round(max(slot_kw, default=0.0), 2),
        missed_windows=missed_windows,
        degradation_score=round(total_deg, 2),
    )


def _build_explainability(
    *,
    delivery: Delivery,
    chosen: Vehicle,
    chosen_kwh: float,
    chosen_arr_soc: float,
    all_vehicles: list[Vehicle],
    free_driver_count: int,
    route_lookup: dict[tuple[str, str], RouteMatrix],
    ref_time: datetime,
    load_factor: float,
    grade_factor: float,
    std_rate: float,
    extra_note: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """Generate human-readable reason_text and structured rejected_alternatives_json."""
    rejected: list[dict[str, Any]] = []
    for alt in all_vehicles:
        if alt.id == chosen.id:
            continue
        if alt.status != VehicleStatus.AVAILABLE:
            rejected.append(
                {
                    "vehicle_id": alt.id,
                    "reg_number": alt.reg_number,
                    "rejection_reason": f"Vehicle status is {alt.status.value}",
                    "projected_soc_pct": round(alt.current_soc_pct, 1),
                    "max_payload_kg": alt.max_payload_kg,
                }
            )
            continue

        if delivery.payload_kg > alt.max_payload_kg:
            rejected.append(
                {
                    "vehicle_id": alt.id,
                    "reg_number": alt.reg_number,
                    "rejection_reason": (
                        f"Payload {delivery.payload_kg:.0f} kg exceeds max {alt.max_payload_kg:.0f} kg"
                    ),
                    "projected_soc_pct": round(alt.current_soc_pct, 1),
                    "max_payload_kg": alt.max_payload_kg,
                }
            )
            continue

        _, alt_soc, _, alt_arr, _ = _evaluate_vehicle_for_delivery(
            vehicle=alt,
            from_lat=alt.last_lat if alt.last_lat is not None else 12.9352,
            from_lng=alt.last_lng if alt.last_lng is not None else 77.6245,
            from_soc_pct=alt.current_soc_pct,
            from_time=ref_time,
            delivery=delivery,
            route_lookup=route_lookup,
            origin_key=None,
            load_factor=load_factor,
            grade_factor=grade_factor,
            std_rate_inr=std_rate,
        )

        if alt_soc < alt.min_reserve_soc_pct:
            try:
                bundle = get_or_train_model_bundle()
                vec, _, _, _ = build_feature_vector(
                    current_soc_pct=alt.current_soc_pct,
                    min_reserve_soc_pct=alt.min_reserve_soc_pct,
                    soh_pct=alt.soh_pct,
                    battery_capacity_kwh=alt.battery_capacity_kwh,
                    base_wh_per_km=alt.base_wh_per_km,
                    max_payload_kg=alt.max_payload_kg,
                    distance_km=delivery.distance_km,
                    payload_kg=delivery.payload_kg,
                    elevation_gain_m=delivery.elevation_gain_m,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                )
                delay_p = max(float(bundle["model"].predict_proba(vec)[0, 1]), 0.92)
                ml_note = f"; ML Charge Guard {delay_p * 100:.0f}% AUTO-DELAY risk"
            except Exception:
                ml_note = ""
            reason = (
                f"Would drop to {alt_soc:.1f}% SoC (below {alt.min_reserve_soc_pct:.0f}% reserve{ml_note})"
            )
        elif alt_arr > _ensure_utc(delivery.window_end):
            reason = "Would miss delivery SLA window from current location"
        elif free_driver_count <= 0:
            reason = "No free driver available"
        else:
            reason = (
                f"Higher combined energy/degradation cost (SoH {alt.soh_pct:.1f}%, "
                f"projected {alt_soc:.1f}% SoC)"
            )
        rejected.append(
            {
                "vehicle_id": alt.id,
                "reg_number": alt.reg_number,
                "rejection_reason": reason,
                "projected_soc_pct": round(alt_soc, 1),
                "max_payload_kg": alt.max_payload_kg,
            }
        )

    highlights = "; ".join(
        f"{item['reg_number']}: {item['rejection_reason']}" for item in rejected[:2]
    )
    suffix = f" {extra_note}" if extra_note else ""
    reason_text = (
        f"Assigned {chosen.reg_number} ({chosen.model}): fits {delivery.payload_kg:.0f} kg "
        f"payload, est. {chosen_kwh:.2f} kWh, finishes at {chosen_arr_soc:.1f}% SoC "
        f"(SoH {chosen.soh_pct:.1f}%).{suffix}"
    )
    if highlights:
        reason_text += f" Rejected alternatives — {highlights}."

    return reason_text, rejected


def _schedule_charging(
    *,
    vehicles: list[Vehicle],
    post_trip_soc: dict[int, float],
    post_trip_time: dict[int, datetime],
    stations: list[ChargingStation],
    existing_active_sessions: list[ChargingSession],
    ref_time: datetime,
    peak_tariff_multiplier: float,
    w1: float,
    w2: float,
    w3: float,
) -> tuple[list[PlannedChargeSession], float, float, float, float]:
    """Schedule Charge-Late, Off-Peak AC, and Site-Grid-Cap compliant charging sessions."""
    if not stations:
        return [], 0.0, 0.0, 0.0, 0.0

    slot_ports: dict[int, list[int]] = {s.id: [0] * NUM_SLOTS for s in stations}
    slot_kw: dict[int, list[float]] = {s.id: [0.0] * NUM_SLOTS for s in stations}

    # Respect any currently active charging sessions already occupying station ports & grid cap
    station_map = {s.id: s for s in stations}
    for sess in existing_active_sessions:
        stn = station_map.get(sess.station_id)
        if stn is None:
            continue
        start_dt = _ensure_utc(sess.start_time)
        end_dt = _ensure_utc(sess.end_time)
        start_s = max(0, int((start_dt - ref_time).total_seconds() // (SLOT_MINUTES * 60)))
        end_s = min(NUM_SLOTS, int(((end_dt - ref_time).total_seconds() + SLOT_MINUTES * 60 - 1) // (SLOT_MINUTES * 60)))
        dur_h = max((end_dt - start_dt).total_seconds() / 3600.0, 0.25)
        active_kw = min(stn.max_power_kw, round(sess.planned_kwh / dur_h, 2))
        for t in range(start_s, max(start_s + 1, end_s)):
            if 0 <= t < NUM_SLOTS:
                slot_ports[stn.id][t] += 1
                slot_kw[stn.id][t] += active_kw

    planned: list[PlannedChargeSession] = []
    total_charge_kwh = 0.0
    total_charge_cost = 0.0
    total_charge_deg = 0.0

    # Target 80% SoC (avoids 100% CV lithium-ion stress) for vehicles below 40% post-trip SoC.
    # Schedule highest-power vehicles first so staggered AC slots minimize fleet peak kW.
    needs_charge = [
        v for v in vehicles
        if v.status == VehicleStatus.AVAILABLE and post_trip_soc.get(v.id, v.current_soc_pct) < 40.0
    ]
    needs_charge.sort(
        key=lambda v: (-v.max_ac_kw, post_trip_soc.get(v.id, v.current_soc_pct))
    )

    # Next-shift readiness horizon (~10:00 IST or >= 10h ahead) gives room to stagger AC loads cleanly
    ref_ist = ref_time.astimezone(IST_TZ)
    next_morning_ist = ref_ist.replace(hour=10, minute=0, second=0, microsecond=0)
    if next_morning_ist <= ref_ist + timedelta(hours=6):
        next_morning_ist += timedelta(days=1)
    readiness_slot = min(
        NUM_SLOTS,
        max(
            20,
            int(((next_morning_ist.astimezone(timezone.utc) - ref_time).total_seconds()) // (SLOT_MINUTES * 60)),
        ),
    )

    for veh in needs_charge:
        start_soc = post_trip_soc.get(veh.id, veh.current_soc_pct)
        target_soc = 80.0
        needed_kwh = round(((target_soc - start_soc) / 100.0) * veh.battery_capacity_kwh, 3)
        if needed_kwh <= 0.2:
            continue

        earliest_dt = post_trip_time.get(veh.id, ref_time)
        earliest_slot = max(0, int(((_ensure_utc(earliest_dt) - ref_time).total_seconds() + SLOT_MINUTES * 60 - 1) // (SLOT_MINUTES * 60)))
        if earliest_slot >= NUM_SLOTS:
            continue

        search_end_slot = max(earliest_slot + 1, readiness_slot)
        current_combined_peak = max(
            (sum(slot_kw[s.id][t] for s in stations) for t in range(NUM_SLOTS)),
            default=0.0,
        )
        best_candidate: Optional[tuple[float, ChargingStation, int, int, float]] = None

        for stn in stations:
            if stn.status == StationStatus.OFFLINE or stn.total_ports <= 0:
                continue
            if stn.charger_type == ChargerType.DC and veh.max_dc_kw <= 0:
                continue

            raw_power = (
                min(veh.max_ac_kw, stn.max_power_kw)
                if stn.charger_type == ChargerType.AC
                else min(veh.max_dc_kw, stn.max_power_kw)
            )
            charge_kw = min(max(raw_power, 3.0), stn.site_grid_cap_kw)
            if charge_kw <= 0:
                continue

            slots_needed = max(1, int(((needed_kwh / charge_kw) * 60.0 + SLOT_MINUTES - 1) // SLOT_MINUTES))
            window_limit = min(NUM_SLOTS, max(search_end_slot, earliest_slot + slots_needed))
            if earliest_slot + slots_needed > window_limit:
                continue

            # Evaluate every contiguous window inside [earliest_slot, window_limit - slots_needed]
            for s_idx in range(earliest_slot, window_limit - slots_needed + 1):
                feasible = True
                peak_after = 0.0
                combined_peak_after = 0.0
                for t in range(s_idx, s_idx + slots_needed):
                    if slot_ports[stn.id][t] + 1 > stn.total_ports:
                        feasible = False
                        break
                    if slot_kw[stn.id][t] + charge_kw > stn.site_grid_cap_kw + 1e-6:
                        feasible = False
                        break
                    peak_after = max(peak_after, slot_kw[stn.id][t] + charge_kw)
                    total_slot_kw = sum(slot_kw[other.id][t] for other in stations) + charge_kw
                    combined_peak_after = max(combined_peak_after, total_slot_kw)
                if not feasible:
                    continue

                win_start = ref_time + timedelta(minutes=s_idx * SLOT_MINUTES)
                duration_min = (needed_kwh / charge_kw) * 60.0
                cost_inr = _charge_energy_cost(
                    stn, win_start, duration_min, needed_kwh, peak_tariff_multiplier
                )
                # "Charge late": finish close to next-morning shift readiness to minimize high-SoC dwell
                finish_slot = s_idx + slots_needed
                dwell_hours = max(0.0, (window_limit - finish_slot) * (SLOT_MINUTES / 60.0))
                deg = compute_degradation_score(
                    arrival_soc_pct=start_soc,
                    soh_pct=veh.soh_pct,
                    charge_kw=charge_kw,
                    battery_capacity_kwh=veh.battery_capacity_kwh,
                    charger_type=stn.charger_type,
                    target_soc_pct=target_soc,
                    unnecessary_dc=(stn.charger_type == ChargerType.DC),
                    high_soc_dwell_hours=dwell_hours,
                )

                # Penalize overlapping site/fleet peak growth strongly so off-peak bays stagger loads
                new_peak_excess = max(0.0, combined_peak_after - max(current_combined_peak, charge_kw))
                score = (
                    w1 * cost_inr
                    + w2 * deg
                    + w3 * combined_peak_after * 2.0
                    + w3 * new_peak_excess * 18.0
                )
                if best_candidate is None or score < best_candidate[0]:
                    best_candidate = (score, stn, s_idx, slots_needed, charge_kw)

        if best_candidate is None:
            continue

        _, stn, s_idx, slots_needed, charge_kw = best_candidate
        win_start = ref_time + timedelta(minutes=s_idx * SLOT_MINUTES)
        duration_min = (needed_kwh / charge_kw) * 60.0
        win_end = win_start + timedelta(minutes=duration_min)
        cost_inr = _charge_energy_cost(stn, win_start, duration_min, needed_kwh, peak_tariff_multiplier)

        # Allocate specific free port number and reserve grid headroom
        used_ports_max = max(slot_ports[stn.id][s_idx : s_idx + slots_needed])
        port_no = min(stn.total_ports, used_ports_max + 1)
        for t in range(s_idx, s_idx + slots_needed):
            slot_ports[stn.id][t] += 1
            slot_kw[stn.id][t] += charge_kw

        band_label, _ = get_tariff_band_and_rate(
            stn.tariff_schedule_json, win_start, peak_tariff_multiplier=peak_tariff_multiplier
        )
        if stn.charger_type == ChargerType.DC:
            strategy = ChargingStrategy.PARTIAL_DC_TOPUP
        elif s_idx >= earliest_slot + 2:
            strategy = ChargingStrategy.CHARGE_LATE
        elif band_label.upper() == "OFF_PEAK":
            strategy = ChargingStrategy.OFF_PEAK_AC
        else:
            strategy = ChargingStrategy.CHARGE_LATE

        window_limit = min(NUM_SLOTS, max(search_end_slot, earliest_slot + slots_needed))
        dwell_hours = max(0.0, (window_limit - (s_idx + slots_needed)) * (SLOT_MINUTES / 60.0))
        deg = compute_degradation_score(
            arrival_soc_pct=start_soc,
            soh_pct=veh.soh_pct,
            charge_kw=charge_kw,
            battery_capacity_kwh=veh.battery_capacity_kwh,
            charger_type=stn.charger_type,
            target_soc_pct=target_soc,
            unnecessary_dc=(stn.charger_type == ChargerType.DC),
            high_soc_dwell_hours=dwell_hours,
        )

        planned.append(
            PlannedChargeSession(
                vehicle=veh,
                station=stn,
                port_no=port_no,
                start_time=win_start,
                end_time=win_end,
                start_soc_pct=round(start_soc, 1),
                target_soc_pct=target_soc,
                planned_kwh=needed_kwh,
                estimated_cost_inr=cost_inr,
                charging_strategy=strategy,
                charge_kw=charge_kw,
            )
        )
        total_charge_kwh += needed_kwh
        total_charge_cost += cost_inr
        total_charge_deg += deg

    # Peak simultaneous kW across all stations in any 30-min slot
    combined_slot_kw = [
        sum(slot_kw[s.id][t] for s in stations) for t in range(NUM_SLOTS)
    ]
    peak_kw = round(max(combined_slot_kw, default=0.0), 2)
    return (
        planned,
        round(total_charge_kwh, 2),
        round(total_charge_cost, 2),
        peak_kw,
        round(total_charge_deg, 2),
    )


def run_optimized(
    *,
    all_vehicles: list[Vehicle],
    free_drivers: list[User],
    deliveries: list[Delivery],
    stations: list[ChargingStation],
    existing_active_sessions: list[ChargingSession],
    route_lookup: dict[tuple[str, str], RouteMatrix],
    ref_time: datetime,
    urgent_delivery_ids: set[int],
    peak_tariff_multiplier: float,
    weights: dict[str, float],
    load_factor: float,
    grade_factor: float,
) -> SolverPlan:
    """Solve EV routing & charging via Google OR-Tools pywrapcp + partial DC fallback."""
    eligible_vehicles = [v for v in all_vehicles if v.status == VehicleStatus.AVAILABLE]
    std_rate = get_average_standard_rate(stations, peak_tariff_multiplier)
    w1 = weights["w1_energy_cost"]
    w2 = weights["w2_degradation"]
    w3 = weights["w3_peak_power"]
    w4 = weights["w4_late_penalty"]

    if not eligible_vehicles or not free_drivers or not deliveries:
        unserved = [
            {
                "delivery_id": d.id,
                "order_code": d.order_code,
                "reason": "No available EVs or drivers" if deliveries else "No pending deliveries",
            }
            for d in deliveries
        ]
        charge_sessions, c_kwh, c_cost, c_peak, c_deg = _schedule_charging(
            vehicles=eligible_vehicles,
            post_trip_soc={v.id: v.current_soc_pct for v in eligible_vehicles},
            post_trip_time={v.id: ref_time for v in eligible_vehicles},
            stations=stations,
            existing_active_sessions=existing_active_sessions,
            ref_time=ref_time,
            peak_tariff_multiplier=peak_tariff_multiplier,
            w1=w1,
            w2=w2,
            w3=w3,
        )
        return SolverPlan(
            assignments=[],
            unserved_deliveries=unserved,
            charging_sessions=charge_sessions,
            metrics=ComparisonMetrics(
                total_kwh=c_kwh,
                cost_inr=c_cost,
                peak_kw=c_peak,
                missed_windows=len(unserved),
                degradation_score=c_deg,
            ),
            solver_backend="ORTOOLS_PYWRAPCP",
        )

    num_vehicles = len(eligible_vehicles)
    num_deliveries = len(deliveries)
    # Nodes: 0 = depot end, 1..V = vehicle start positions, V+1..V+D = delivery nodes
    num_nodes = 1 + num_vehicles + num_deliveries
    starts = [1 + idx for idx in range(num_vehicles)]
    ends = [0] * num_vehicles

    manager = pywrapcp.RoutingIndexManager(num_nodes, num_vehicles, starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    def _node_coords(node: int) -> tuple[float, float, Optional[str]]:
        if node == 0:
            return 12.9352, 77.6245, "DEPOT_KORAMANGALA"
        if 1 <= node <= num_vehicles:
            veh = eligible_vehicles[node - 1]
            return (
                veh.last_lat if veh.last_lat is not None else 12.9352,
                veh.last_lng if veh.last_lng is not None else 77.6245,
                None,
            )
        deliv = deliveries[node - 1 - num_vehicles]
        return deliv.drop_lat, deliv.drop_lng, f"{deliv.order_code}_DROP"

    # Register vehicle-specific cost, time, and Wh-energy callbacks
    cost_cbs: list[int] = []
    time_cbs: list[int] = []
    wh_cbs: list[int] = []

    for v_idx, veh in enumerate(eligible_vehicles):

        def _make_callbacks(vehicle: Vehicle):
            def _arc_cost(from_index: int, to_index: int) -> int:
                from_node = manager.IndexToNode(from_index)
                to_node = manager.IndexToNode(to_index)
                if to_node == 0 or 1 <= to_node <= num_vehicles:
                    return 0
                deliv = deliveries[to_node - 1 - num_vehicles]
                if deliv.payload_kg > vehicle.max_payload_kg:
                    return 10_000_000
                f_lat, f_lng, f_key = _node_coords(from_node)
                total_kwh, arr_soc, cost_inr, _, _ = _evaluate_vehicle_for_delivery(
                    vehicle=vehicle,
                    from_lat=f_lat,
                    from_lng=f_lng,
                    from_soc_pct=vehicle.current_soc_pct,
                    from_time=ref_time,
                    delivery=deliv,
                    route_lookup=route_lookup,
                    origin_key=f_key,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                    std_rate_inr=std_rate,
                )
                deg = compute_degradation_score(
                    arrival_soc_pct=max(0.0, arr_soc),
                    soh_pct=vehicle.soh_pct,
                )
                # Integer scaled objective (x100)
                return max(1, int(round((w1 * cost_inr + w2 * deg) * 100)))

            def _transit_time(from_index: int, to_index: int) -> int:
                from_node = manager.IndexToNode(from_index)
                to_node = manager.IndexToNode(to_index)
                if to_node == 0 or 1 <= to_node <= num_vehicles:
                    return 0
                deliv = deliveries[to_node - 1 - num_vehicles]
                f_lat, f_lng, f_key = _node_coords(from_node)
                deadhead = _lookup_leg(
                    route_lookup,
                    f_key,
                    f"{deliv.order_code}_PICKUP",
                    f_lat,
                    f_lng,
                    deliv.pickup_lat,
                    deliv.pickup_lng,
                )
                return max(1, int(round(deadhead.duration_min + deliv.est_duration_min)))

            def _transit_wh(from_index: int, to_index: int) -> int:
                from_node = manager.IndexToNode(from_index)
                to_node = manager.IndexToNode(to_index)
                if to_node == 0 or 1 <= to_node <= num_vehicles:
                    return 0
                deliv = deliveries[to_node - 1 - num_vehicles]
                f_lat, f_lng, f_key = _node_coords(from_node)
                total_kwh, _, _, _, _ = _evaluate_vehicle_for_delivery(
                    vehicle=vehicle,
                    from_lat=f_lat,
                    from_lng=f_lng,
                    from_soc_pct=vehicle.current_soc_pct,
                    from_time=ref_time,
                    delivery=deliv,
                    route_lookup=route_lookup,
                    origin_key=f_key,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                    std_rate_inr=std_rate,
                )
                return max(1, int(round(total_kwh * 1000.0)))

            return _arc_cost, _transit_time, _transit_wh

        c_fn, t_fn, e_fn = _make_callbacks(veh)
        c_idx = routing.RegisterTransitCallback(c_fn)
        t_idx = routing.RegisterTransitCallback(t_fn)
        e_idx = routing.RegisterTransitCallback(e_fn)
        cost_cbs.append(c_idx)
        time_cbs.append(t_idx)
        wh_cbs.append(e_idx)
        routing.SetArcCostEvaluatorOfVehicle(c_idx, v_idx)

    # Time window dimension (horizon 1440 min, up to 240 min waiting slack at pickups)
    routing.AddDimensionWithVehicleTransits(time_cbs, 240, 1440, True, "Time")
    time_dim = routing.GetDimensionOrDie("Time")

    # Usable Wh dimension before breaching min_reserve_soc_pct (per-vehicle End max)
    usable_wh_caps = [
        max(
            0,
            int(
                round(
                    max(0.0, v.current_soc_pct - v.min_reserve_soc_pct)
                    / 100.0
                    * v.battery_capacity_kwh
                    * 1000.0
                )
            ),
        )
        for v in eligible_vehicles
    ]
    max_wh_cap = max(usable_wh_caps, default=1)
    routing.AddDimensionWithVehicleTransits(wh_cbs, 0, max_wh_cap, True, "EnergyWh")
    energy_dim = routing.GetDimensionOrDie("EnergyWh")
    for v_idx, cap_wh in enumerate(usable_wh_caps):
        energy_dim.CumulVar(routing.End(v_idx)).SetMax(cap_wh)

    # Hard payload filter + time window constraints + priority-weighted disjunctions
    expired_delivery_ids: set[int] = set()
    for d_idx, deliv in enumerate(deliveries):
        node = 1 + num_vehicles + d_idx
        index = manager.NodeToIndex(node)

        allowed_v = [
            v_idx for v_idx, veh in enumerate(eligible_vehicles)
            if veh.max_payload_kg >= deliv.payload_kg
        ]
        for v_idx, veh in enumerate(eligible_vehicles):
            if veh.max_payload_kg < deliv.payload_kg:
                routing.VehicleVar(index).RemoveValue(v_idx)

        w_start = max(0, int((_ensure_utc(deliv.window_start) - ref_time).total_seconds() // 60))
        w_end = int((_ensure_utc(deliv.window_end) - ref_time).total_seconds() // 60)
        is_urgent = deliv.priority == DeliveryPriority.URGENT or deliv.id in urgent_delivery_ids
        prio_mult = 5 if is_urgent else PRIORITY_WEIGHT[deliv.priority]

        if w_end < 0 or w_end < w_start or not allowed_v:
            expired_delivery_ids.add(deliv.id)
            routing.AddDisjunction([index], 1)
        else:
            time_dim.CumulVar(index).SetRange(w_start, min(1440, w_end))
            # Scaled penalty so OR-Tools strongly prefers serving urgent and feasible deliveries
            unserved_penalty = int(round(w4 * prio_mult * 100))
            routing.AddDisjunction([index], unserved_penalty)

    # Hard driver availability constraint: active routes <= available drivers
    solver = routing.solver()
    used_vehicle_vars = [
        routing.NextVar(routing.Start(v_idx)) != routing.End(v_idx)
        for v_idx in range(num_vehicles)
    ]
    solver.Add(solver.Sum(used_vehicle_vars) <= len(free_drivers))

    search_params = pywrapcp.DefaultRoutingSearchParameters()
    search_params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    search_params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search_params.time_limit.seconds = 2

    solution = routing.SolveWithParameters(search_params)

    assignments: list[PlannedAssignment] = []
    assigned_delivery_ids: set[int] = set()
    post_trip_soc: dict[int, float] = {v.id: v.current_soc_pct for v in eligible_vehicles}
    post_trip_time: dict[int, datetime] = {v.id: ref_time for v in eligible_vehicles}
    post_trip_lat: dict[int, float] = {
        v.id: (v.last_lat if v.last_lat is not None else 12.9352) for v in eligible_vehicles
    }
    post_trip_lng: dict[int, float] = {
        v.id: (v.last_lng if v.last_lng is not None else 77.6245) for v in eligible_vehicles
    }
    used_driver_ids: set[int] = set()
    vehicle_driver_map: dict[int, User] = {}
    solver_backend = "ORTOOLS_PYWRAPCP"

    def _assign_driver_for_vehicle(veh: Vehicle) -> Optional[User]:
        if veh.id in vehicle_driver_map:
            return vehicle_driver_map[veh.id]
        if veh.assigned_driver_id:
            preferred = next(
                (d for d in free_drivers if d.id == veh.assigned_driver_id and d.id not in used_driver_ids),
                None,
            )
            if preferred is not None:
                used_driver_ids.add(preferred.id)
                vehicle_driver_map[veh.id] = preferred
                return preferred
        pool_drv = next((d for d in free_drivers if d.id not in used_driver_ids), None)
        if pool_drv is not None:
            used_driver_ids.add(pool_drv.id)
            vehicle_driver_map[veh.id] = pool_drv
        return pool_drv

    if solution is not None:
        # First bind vehicles that were actively routed and already own a free assigned driver
        routed_indices = [
            v_idx for v_idx in range(num_vehicles)
            if not routing.IsEnd(solution.Value(routing.NextVar(routing.Start(v_idx))))
        ]
        for v_idx in routed_indices:
            veh = eligible_vehicles[v_idx]
            if veh.assigned_driver_id:
                _assign_driver_for_vehicle(veh)

        for v_idx in routed_indices:
            veh = eligible_vehicles[v_idx]
            drv = _assign_driver_for_vehicle(veh)
            index = routing.Start(v_idx)
            cur_soc = veh.current_soc_pct
            cur_time = ref_time
            cur_lat = post_trip_lat[veh.id]
            cur_lng = post_trip_lng[veh.id]
            cur_key: Optional[str] = None

            while not routing.IsEnd(index):
                next_index = solution.Value(routing.NextVar(index))
                if routing.IsEnd(next_index):
                    break
                node = manager.IndexToNode(next_index)
                deliv = deliveries[node - 1 - num_vehicles]
                trip_kwh, arr_soc, trip_cost, arr_time, _ = _evaluate_vehicle_for_delivery(
                    vehicle=veh,
                    from_lat=cur_lat,
                    from_lng=cur_lng,
                    from_soc_pct=cur_soc,
                    from_time=cur_time,
                    delivery=deliv,
                    route_lookup=route_lookup,
                    origin_key=cur_key,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                    std_rate_inr=std_rate,
                )
                deg = compute_degradation_score(
                    arrival_soc_pct=arr_soc,
                    soh_pct=veh.soh_pct,
                )
                reason_text, rejected = _build_explainability(
                    delivery=deliv,
                    chosen=veh,
                    chosen_kwh=trip_kwh,
                    chosen_arr_soc=arr_soc,
                    all_vehicles=all_vehicles,
                    free_driver_count=len(free_drivers),
                    route_lookup=route_lookup,
                    ref_time=ref_time,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                    std_rate=std_rate,
                )
                assignments.append(
                    PlannedAssignment(
                        delivery=deliv,
                        vehicle=veh,
                        driver=drv,
                        estimated_kwh=trip_kwh,
                        projected_arrival_soc_pct=arr_soc,
                        estimated_cost_inr=trip_cost,
                        degradation_score=deg,
                        reason_text=reason_text,
                        rejected_alternatives_json=rejected,
                        arrival_time=arr_time,
                        is_urgent=(deliv.priority == DeliveryPriority.URGENT or deliv.id in urgent_delivery_ids),
                    )
                )
                assigned_delivery_ids.add(deliv.id)
                cur_soc = arr_soc
                cur_time = arr_time
                cur_lat = deliv.drop_lat
                cur_lng = deliv.drop_lng
                cur_key = f"{deliv.order_code}_DROP"
                index = next_index

            post_trip_soc[veh.id] = cur_soc
            post_trip_time[veh.id] = cur_time
            post_trip_lat[veh.id] = cur_lat
            post_trip_lng[veh.id] = cur_lng
    else:
        solver_backend = "DETERMINISTIC_FALLBACK"

    # Stage B / Fallback: try direct deterministic assignment (if fallback) or partial DC top-up
    midroute_sessions: list[PlannedChargeSession] = []
    remaining_deliveries = [d for d in deliveries if d.id not in assigned_delivery_ids]
    remaining_deliveries.sort(
        key=lambda d: (
            -(5 if (d.priority == DeliveryPriority.URGENT or d.id in urgent_delivery_ids) else PRIORITY_WEIGHT[d.priority]),
            _ensure_utc(d.window_end),
        )
    )

    dc_stations = [
        s for s in stations
        if s.charger_type == ChargerType.DC and s.status != StationStatus.OFFLINE and s.available_ports > 0
    ]

    for deliv in remaining_deliveries:
        if deliv.id in expired_delivery_ids:
            continue
        w_end = _ensure_utc(deliv.window_end)
        # 1. Try direct fit if solver used fallback
        placed = False
        if solver_backend == "DETERMINISTIC_FALLBACK":
            direct_cands: list[tuple[float, Vehicle, float, float, float, datetime]] = []
            for veh in eligible_vehicles:
                if deliv.payload_kg > veh.max_payload_kg:
                    continue
                if veh.id not in vehicle_driver_map and len(used_driver_ids) >= len(free_drivers):
                    continue
                t_kwh, arr_soc, c_inr, arr_dt, _ = _evaluate_vehicle_for_delivery(
                    vehicle=veh,
                    from_lat=post_trip_lat[veh.id],
                    from_lng=post_trip_lng[veh.id],
                    from_soc_pct=post_trip_soc[veh.id],
                    from_time=post_trip_time[veh.id],
                    delivery=deliv,
                    route_lookup=route_lookup,
                    origin_key=None,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                    std_rate_inr=std_rate,
                )
                if arr_soc >= veh.min_reserve_soc_pct and arr_dt <= w_end:
                    deg = compute_degradation_score(arrival_soc_pct=arr_soc, soh_pct=veh.soh_pct)
                    score = w1 * c_inr + w2 * deg
                    direct_cands.append((score, veh, t_kwh, arr_soc, c_inr, arr_dt))
            if direct_cands:
                direct_cands.sort(key=lambda item: item[0])
                _, veh, t_kwh, arr_soc, c_inr, arr_dt = direct_cands[0]
                drv = _assign_driver_for_vehicle(veh)
                deg = compute_degradation_score(arrival_soc_pct=arr_soc, soh_pct=veh.soh_pct)
                reason_text, rejected = _build_explainability(
                    delivery=deliv,
                    chosen=veh,
                    chosen_kwh=t_kwh,
                    chosen_arr_soc=arr_soc,
                    all_vehicles=all_vehicles,
                    free_driver_count=len(free_drivers),
                    route_lookup=route_lookup,
                    ref_time=ref_time,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                    std_rate=std_rate,
                )
                assignments.append(
                    PlannedAssignment(
                        delivery=deliv,
                        vehicle=veh,
                        driver=drv,
                        estimated_kwh=t_kwh,
                        projected_arrival_soc_pct=arr_soc,
                        estimated_cost_inr=c_inr,
                        degradation_score=deg,
                        reason_text=reason_text,
                        rejected_alternatives_json=rejected,
                        arrival_time=arr_dt,
                        is_urgent=(deliv.priority == DeliveryPriority.URGENT or deliv.id in urgent_delivery_ids),
                    )
                )
                assigned_delivery_ids.add(deliv.id)
                post_trip_soc[veh.id] = arr_soc
                post_trip_time[veh.id] = arr_dt
                post_trip_lat[veh.id] = deliv.drop_lat
                post_trip_lng[veh.id] = deliv.drop_lng
                placed = True

        if placed or not dc_stations:
            continue

        # 2. Try mid-route partial DC top-up when direct SoC fell short of reserve
        best_topup: Optional[tuple[float, Vehicle, ChargingStation, float, float, float, datetime, datetime, datetime, float, float]] = None
        for veh in eligible_vehicles:
            if deliv.payload_kg > veh.max_payload_kg or veh.max_dc_kw <= 0:
                continue
            if veh.id not in vehicle_driver_map and len(used_driver_ids) >= len(free_drivers):
                continue

            v_soc = post_trip_soc[veh.id]
            v_lat = post_trip_lat[veh.id]
            v_lng = post_trip_lng[veh.id]
            v_time = post_trip_time[veh.id]

            for stn in dc_stations:
                leg_to_stn = estimate_road_leg(v_lat, v_lng, stn.lat, stn.lng)
                e_to_stn = compute_trip_energy(
                    distance_km=leg_to_stn.distance_km,
                    base_wh_per_km=veh.base_wh_per_km,
                    battery_capacity_kwh=veh.battery_capacity_kwh,
                    current_soc_pct=v_soc,
                    soh_pct=veh.soh_pct,
                    payload_kg=0.0,
                    max_payload_kg=veh.max_payload_kg,
                    elevation_gain_m=leg_to_stn.elevation_gain_m,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                )
                soc_at_stn = e_to_stn.projected_arrival_soc_pct
                if soc_at_stn < 5.0:
                    continue

                stn_arrival = v_time + timedelta(minutes=leg_to_stn.duration_min)
                deadhead = estimate_road_leg(stn.lat, stn.lng, deliv.pickup_lat, deliv.pickup_lng)
                dh_e = compute_trip_energy(
                    distance_km=deadhead.distance_km,
                    base_wh_per_km=veh.base_wh_per_km,
                    battery_capacity_kwh=veh.battery_capacity_kwh,
                    current_soc_pct=100.0,
                    soh_pct=veh.soh_pct,
                    payload_kg=0.0,
                    max_payload_kg=veh.max_payload_kg,
                    elevation_gain_m=deadhead.elevation_gain_m,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                )
                haul_e = compute_trip_energy(
                    distance_km=deliv.distance_km,
                    base_wh_per_km=veh.base_wh_per_km,
                    battery_capacity_kwh=veh.battery_capacity_kwh,
                    current_soc_pct=100.0,
                    soh_pct=veh.soh_pct,
                    payload_kg=deliv.payload_kg,
                    max_payload_kg=veh.max_payload_kg,
                    elevation_gain_m=deliv.elevation_gain_m,
                    load_factor=load_factor,
                    grade_factor=grade_factor,
                )
                trip_kwh = round(e_to_stn.estimated_kwh + dh_e.estimated_kwh + haul_e.estimated_kwh, 3)
                need_soc_for_leg = ((dh_e.estimated_kwh + haul_e.estimated_kwh) / veh.battery_capacity_kwh) * 100.0
                target_soc = min(80.0, max(soc_at_stn, veh.min_reserve_soc_pct + need_soc_for_leg + 4.0))
                if target_soc - soc_at_stn <= 0.5:
                    continue

                topup_kwh = round(((target_soc - soc_at_stn) / 100.0) * veh.battery_capacity_kwh, 3)
                charge_kw = min(veh.max_dc_kw, stn.max_power_kw, stn.site_grid_cap_kw)
                charge_min = (topup_kwh / max(charge_kw, 1.0)) * 60.0
                charge_end = stn_arrival + timedelta(minutes=charge_min)
                pickup_arr = charge_end + timedelta(minutes=deadhead.duration_min)
                drop_arr = max(pickup_arr, _ensure_utc(deliv.window_start)) + timedelta(
                    minutes=deliv.est_duration_min
                )
                final_soc = round(target_soc - ((dh_e.estimated_kwh + haul_e.estimated_kwh) / veh.battery_capacity_kwh) * 100.0, 2)

                if drop_arr > w_end or final_soc < veh.min_reserve_soc_pct:
                    continue

                topup_cost = _charge_energy_cost(
                    stn, stn_arrival, charge_min, topup_kwh, peak_tariff_multiplier
                )
                trip_cost = round(trip_kwh * std_rate + topup_cost, 2)
                deg = compute_degradation_score(
                    arrival_soc_pct=final_soc,
                    soh_pct=veh.soh_pct,
                    charge_kw=charge_kw,
                    battery_capacity_kwh=veh.battery_capacity_kwh,
                    charger_type=ChargerType.DC,
                    target_soc_pct=target_soc,
                    unnecessary_dc=False,
                )
                score = w1 * trip_cost + w2 * deg
                if best_topup is None or score < best_topup[0]:
                    best_topup = (
                        score,
                        veh,
                        stn,
                        topup_kwh,
                        charge_kw,
                        soc_at_stn,
                        stn_arrival,
                        charge_end,
                        drop_arr,
                        target_soc,
                        final_soc,
                    )

        if best_topup is not None:
            (
                _,
                veh,
                stn,
                topup_kwh,
                charge_kw,
                soc_at_stn,
                stn_arrival,
                charge_end,
                drop_arr,
                target_soc,
                final_soc,
            ) = best_topup
            drv = _assign_driver_for_vehicle(veh)
            topup_cost = _charge_energy_cost(
                stn,
                stn_arrival,
                (charge_end - stn_arrival).total_seconds() / 60.0,
                topup_kwh,
                peak_tariff_multiplier,
            )
            leg_to_stn = estimate_road_leg(post_trip_lat[veh.id], post_trip_lng[veh.id], stn.lat, stn.lng)
            deadhead = estimate_road_leg(stn.lat, stn.lng, deliv.pickup_lat, deliv.pickup_lng)
            e_leg1 = compute_trip_energy(
                distance_km=leg_to_stn.distance_km,
                base_wh_per_km=veh.base_wh_per_km,
                battery_capacity_kwh=veh.battery_capacity_kwh,
                current_soc_pct=post_trip_soc[veh.id],
                soh_pct=veh.soh_pct,
                payload_kg=0.0,
                max_payload_kg=veh.max_payload_kg,
                elevation_gain_m=leg_to_stn.elevation_gain_m,
                load_factor=load_factor,
                grade_factor=grade_factor,
            )
            e_dh = compute_trip_energy(
                distance_km=deadhead.distance_km,
                base_wh_per_km=veh.base_wh_per_km,
                battery_capacity_kwh=veh.battery_capacity_kwh,
                current_soc_pct=target_soc,
                soh_pct=veh.soh_pct,
                payload_kg=0.0,
                max_payload_kg=veh.max_payload_kg,
                elevation_gain_m=deadhead.elevation_gain_m,
                load_factor=load_factor,
                grade_factor=grade_factor,
            )
            e_haul = compute_trip_energy(
                distance_km=deliv.distance_km,
                base_wh_per_km=veh.base_wh_per_km,
                battery_capacity_kwh=veh.battery_capacity_kwh,
                current_soc_pct=e_dh.projected_arrival_soc_pct,
                soh_pct=veh.soh_pct,
                payload_kg=deliv.payload_kg,
                max_payload_kg=veh.max_payload_kg,
                elevation_gain_m=deliv.elevation_gain_m,
                load_factor=load_factor,
                grade_factor=grade_factor,
            )
            trip_kwh = round(e_leg1.estimated_kwh + e_dh.estimated_kwh + e_haul.estimated_kwh, 3)
            trip_cost = round(trip_kwh * std_rate, 2)
            deg = compute_degradation_score(
                arrival_soc_pct=final_soc,
                soh_pct=veh.soh_pct,
                charge_kw=charge_kw,
                battery_capacity_kwh=veh.battery_capacity_kwh,
                charger_type=ChargerType.DC,
                target_soc_pct=target_soc,
                unnecessary_dc=False,
            )
            note = (
                f"Inserted partial DC top-up (+{topup_kwh:.2f} kWh to {target_soc:.0f}% SoC "
                f"at {stn.name}) to maintain {veh.min_reserve_soc_pct:.0f}% reserve."
            )
            reason_text, rejected = _build_explainability(
                delivery=deliv,
                chosen=veh,
                chosen_kwh=trip_kwh,
                chosen_arr_soc=final_soc,
                all_vehicles=all_vehicles,
                free_driver_count=len(free_drivers),
                route_lookup=route_lookup,
                ref_time=ref_time,
                load_factor=load_factor,
                grade_factor=grade_factor,
                std_rate=std_rate,
                extra_note=note,
            )
            assignments.append(
                PlannedAssignment(
                    delivery=deliv,
                    vehicle=veh,
                    driver=drv,
                    estimated_kwh=trip_kwh,
                    projected_arrival_soc_pct=final_soc,
                    estimated_cost_inr=trip_cost,
                    degradation_score=deg,
                    reason_text=reason_text,
                    rejected_alternatives_json=rejected,
                    arrival_time=drop_arr,
                    is_urgent=(deliv.priority == DeliveryPriority.URGENT or deliv.id in urgent_delivery_ids),
                )
            )
            midroute_sessions.append(
                PlannedChargeSession(
                    vehicle=veh,
                    station=stn,
                    port_no=1,
                    start_time=stn_arrival,
                    end_time=charge_end,
                    start_soc_pct=round(soc_at_stn, 1),
                    target_soc_pct=round(target_soc, 1),
                    planned_kwh=topup_kwh,
                    estimated_cost_inr=topup_cost,
                    charging_strategy=ChargingStrategy.PARTIAL_DC_TOPUP,
                    charge_kw=charge_kw,
                )
            )
            assigned_delivery_ids.add(deliv.id)
            post_trip_soc[veh.id] = final_soc
            post_trip_time[veh.id] = drop_arr
            post_trip_lat[veh.id] = deliv.drop_lat
            post_trip_lng[veh.id] = deliv.drop_lng

    unserved_deliveries = []
    for deliv in deliveries:
        if deliv.id not in assigned_delivery_ids:
            max_cap = max((v.max_payload_kg for v in eligible_vehicles), default=0.0)
            if deliv.payload_kg > max_cap:
                reason = f"Payload {deliv.payload_kg:.0f} kg exceeds maximum fleet capacity ({max_cap:.0f} kg)"
            elif deliv.id in expired_delivery_ids:
                reason = "Delivery window expired or infeasible prior to optimization start"
            else:
                reason = "No feasible EV within reserve SoC, driver pool, and SLA window"
            unserved_deliveries.append(
                {
                    "delivery_id": deliv.id,
                    "order_code": deliv.order_code,
                    "reason": reason,
                }
            )

    # Stage D: Charge-Late + Off-Peak AC + Site-Grid-Cap recovery charging
    # Convert mid-route DC sessions into slot reservations so recovery charging respects total site load
    combined_active_for_slots: list[Any] = list(existing_active_sessions) + [
        ChargingSession(
            vehicle_id=ms.vehicle.id,
            station_id=ms.station.id,
            port_no=ms.port_no,
            start_time=ms.start_time,
            end_time=ms.end_time,
            start_soc_pct=ms.start_soc_pct,
            target_soc_pct=ms.target_soc_pct,
            planned_kwh=ms.planned_kwh,
            estimated_cost_inr=ms.estimated_cost_inr,
            charging_strategy=ms.charging_strategy,
            status=ChargingSessionStatus.SCHEDULED,
            data_source=ms.vehicle.data_source,
            is_estimated=True,
        )
        for ms in midroute_sessions
    ]
    recovery_sessions, rec_kwh, rec_cost, rec_peak, rec_deg = _schedule_charging(
        vehicles=eligible_vehicles,
        post_trip_soc=post_trip_soc,
        post_trip_time=post_trip_time,
        stations=stations,
        existing_active_sessions=combined_active_for_slots,
        ref_time=ref_time,
        peak_tariff_multiplier=peak_tariff_multiplier,
        w1=w1,
        w2=w2,
        w3=w3,
    )

    all_sessions = midroute_sessions + recovery_sessions
    trip_deg_sum = sum(a.degradation_score for a in assignments)
    mid_peak = max((s.charge_kw for s in midroute_sessions), default=0.0)

    # Compute apples-to-apples shift energy & cost (without double-counting battery inventory gains)
    veh_trip_kwh: dict[int, float] = {}
    for a in assignments:
        veh_trip_kwh[a.vehicle.id] = veh_trip_kwh.get(a.vehicle.id, 0.0) + a.estimated_kwh

    session_rate_by_veh: dict[int, float] = {}
    for s in all_sessions:
        if s.planned_kwh > 0:
            session_rate_by_veh[s.vehicle.id] = s.estimated_cost_inr / s.planned_kwh

    ac_offpeak_rate = 5.5
    ac_station = next((s for s in stations if s.charger_type == ChargerType.AC), None)
    if ac_station:
        bands = (ac_station.tariff_schedule_json or {}).get("bands", [])
        off_rates = [float(b["rate_inr_per_kwh"]) for b in bands if str(b.get("label", "")).upper() == "OFF_PEAK"]
        if off_rates:
            ac_offpeak_rate = min(off_rates)
    elif stations:
        ac_offpeak_rate = std_rate

    shift_kwh = 0.0
    shift_cost = 0.0
    for veh in eligible_vehicles:
        t_kwh = veh_trip_kwh.get(veh.id, 0.0)
        # Inherited <40% pre-shift deficit (same baseline deficit anchor)
        pre_deficit = max(0.0, ((40.0 - veh.current_soc_pct) / 100.0) * veh.battery_capacity_kwh) if veh.current_soc_pct < 40.0 else 0.0
        rate = session_rate_by_veh.get(veh.id, ac_offpeak_rate)
        v_kwh = t_kwh + pre_deficit
        shift_kwh += v_kwh
        shift_cost += v_kwh * rate

    total_kwh = round(shift_kwh, 2)
    total_cost = round(shift_cost, 2)
    peak_kw = round(max(rec_peak, mid_peak), 2)
    total_deg = round(trip_deg_sum + rec_deg, 2)

    return SolverPlan(
        assignments=assignments,
        unserved_deliveries=unserved_deliveries,
        charging_sessions=all_sessions,
        metrics=ComparisonMetrics(
            total_kwh=total_kwh,
            cost_inr=total_cost,
            peak_kw=peak_kw,
            missed_windows=len(unserved_deliveries),
            degradation_score=total_deg,
        ),
        solver_backend=solver_backend,
    )


def execute_and_persist_optimization(
    db: Session,
    req: OptimizeRequest,
    *,
    triggered_by_user_id: Optional[int],
) -> OptimizeResponse:
    """Run Baseline vs. Optimized solvers and persist audit, assignments, sessions, and alerts."""
    settings = get_settings()
    ref_time = _ensure_utc(req.reference_time) if req.reference_time else datetime.now(timezone.utc)
    weights = _resolve_weights(req)

    all_vehicles = db.scalars(select(Vehicle).order_by(Vehicle.id.asc())).all()
    all_drivers = db.scalars(
        select(User).where(User.role == UserRole.DRIVER, User.is_active.is_(True)).order_by(User.id.asc())
    ).all()

    busy_driver_ids = set(
        db.scalars(
            select(Delivery.assigned_driver_id).where(
                Delivery.assigned_driver_id.is_not(None),
                Delivery.status.in_([DeliveryStatus.IN_PROGRESS, DeliveryStatus.ACCEPTED]),
            )
        ).all()
    )
    free_drivers = [d for d in all_drivers if d.id not in busy_driver_ids]

    target_deliveries = db.scalars(
        select(Delivery)
        .where(Delivery.status.in_([DeliveryStatus.PENDING, DeliveryStatus.ASSIGNED]))
        .order_by(Delivery.window_start.asc(), Delivery.id.asc())
    ).all()

    disabled_ids = set(req.disabled_station_ids)
    stations = [
        s
        for s in db.scalars(select(ChargingStation).order_by(ChargingStation.id.asc())).all()
        if s.id not in disabled_ids and s.status != StationStatus.OFFLINE
    ]
    active_sessions = db.scalars(
        select(ChargingSession).where(ChargingSession.status == ChargingSessionStatus.ACTIVE)
    ).all()

    route_lookup = {
        (rm.origin_id, rm.dest_id): rm
        for rm in db.scalars(select(RouteMatrix)).all()
    }

    baseline_metrics = run_baseline(
        vehicles=all_vehicles,
        free_drivers=free_drivers,
        deliveries=target_deliveries,
        stations=stations,
        existing_active_sessions=active_sessions,
        route_lookup=route_lookup,
        ref_time=ref_time,
        peak_tariff_multiplier=req.peak_tariff_multiplier,
        load_factor=settings.energy_load_factor,
        grade_factor=settings.energy_grade_factor,
    )

    plan = run_optimized(
        all_vehicles=all_vehicles,
        free_drivers=free_drivers,
        deliveries=target_deliveries,
        stations=stations,
        existing_active_sessions=active_sessions,
        route_lookup=route_lookup,
        ref_time=ref_time,
        urgent_delivery_ids=set(req.urgent_delivery_ids),
        peak_tariff_multiplier=req.peak_tariff_multiplier,
        weights=weights,
        load_factor=settings.energy_load_factor,
        grade_factor=settings.energy_grade_factor,
    )

    # Persist OptimizationRun
    opt_run = OptimizationRun(
        triggered_by_user_id=triggered_by_user_id,
        baseline_total_kwh=baseline_metrics.total_kwh,
        baseline_cost_inr=baseline_metrics.cost_inr,
        baseline_peak_kw=baseline_metrics.peak_kw,
        baseline_missed_windows=baseline_metrics.missed_windows,
        baseline_degradation_score=baseline_metrics.degradation_score,
        optimized_total_kwh=plan.metrics.total_kwh,
        optimized_cost_inr=plan.metrics.cost_inr,
        optimized_peak_kw=plan.metrics.peak_kw,
        optimized_missed_windows=plan.metrics.missed_windows,
        optimized_degradation_score=plan.metrics.degradation_score,
        is_estimated=True,
        timestamp=ref_time,
    )
    db.add(opt_run)
    db.flush()

    # Replace previous planned SCHEDULED charging sessions with latest optimized schedule
    db.execute(
        delete(ChargingSession).where(ChargingSession.status == ChargingSessionStatus.SCHEDULED)
    )

    # Update deliveries and persist explainable Assignments
    assignment_outs: list[AssignmentOut] = []
    for item in plan.assignments:
        item.delivery.assigned_vehicle_id = item.vehicle.id
        item.delivery.assigned_driver_id = item.driver.id if item.driver else None
        item.delivery.status = DeliveryStatus.ASSIGNED
        if item.delivery.id in req.urgent_delivery_ids:
            item.delivery.priority = DeliveryPriority.URGENT

        db_assign = Assignment(
            optimization_run_id=opt_run.id,
            delivery_id=item.delivery.id,
            vehicle_id=item.vehicle.id,
            driver_id=item.driver.id if item.driver else None,
            estimated_kwh=item.estimated_kwh,
            projected_arrival_soc_pct=item.projected_arrival_soc_pct,
            estimated_cost_inr=item.estimated_cost_inr,
            degradation_score=item.degradation_score,
            reason_text=item.reason_text,
            rejected_alternatives_json=item.rejected_alternatives_json,
            is_estimated=True,
        )
        db.add(db_assign)
        db.flush()

        assignment_outs.append(
            AssignmentOut(
                id=db_assign.id,
                optimization_run_id=opt_run.id,
                delivery_id=item.delivery.id,
                order_code=item.delivery.order_code,
                vehicle_id=item.vehicle.id,
                reg_number=item.vehicle.reg_number,
                driver_id=item.driver.id if item.driver else None,
                driver_name=item.driver.name if item.driver else None,
                estimated_kwh=item.estimated_kwh,
                projected_arrival_soc_pct=item.projected_arrival_soc_pct,
                estimated_cost_inr=item.estimated_cost_inr,
                degradation_score=item.degradation_score,
                reason_text=item.reason_text,
                rejected_alternatives_json=item.rejected_alternatives_json,
                is_estimated=True,
            )
        )

    session_outs: list[ChargingSessionOut] = []
    for cs in plan.charging_sessions:
        db_cs = ChargingSession(
            vehicle_id=cs.vehicle.id,
            station_id=cs.station.id,
            port_no=cs.port_no,
            start_time=cs.start_time,
            end_time=cs.end_time,
            start_soc_pct=cs.start_soc_pct,
            target_soc_pct=cs.target_soc_pct,
            planned_kwh=cs.planned_kwh,
            estimated_cost_inr=cs.estimated_cost_inr,
            charging_strategy=cs.charging_strategy,
            status=ChargingSessionStatus.SCHEDULED,
            data_source=cs.vehicle.data_source,
            is_estimated=True,
        )
        db.add(db_cs)
        db.flush()
        session_outs.append(
            ChargingSessionOut(
                id=db_cs.id,
                vehicle_id=cs.vehicle.id,
                reg_number=cs.vehicle.reg_number,
                station_id=cs.station.id,
                station_name=cs.station.name,
                port_no=cs.port_no,
                start_time=cs.start_time,
                end_time=cs.end_time,
                start_soc_pct=cs.start_soc_pct,
                target_soc_pct=cs.target_soc_pct,
                planned_kwh=cs.planned_kwh,
                estimated_cost_inr=cs.estimated_cost_inr,
                charging_strategy=cs.charging_strategy,
                status=ChargingSessionStatus.SCHEDULED,
                data_source=cs.vehicle.data_source,
                is_estimated=True,
            )
        )

    # Dispatch concise per-driver assignment notifications & charging reminders (throttled: max 1 digest per driver)
    driver_assignments: dict[int, tuple[User, list[AssignmentOut]]] = {}
    for a_out in assignment_outs:
        if a_out.driver_id:
            drv = next((it.driver for it in plan.assignments if it.driver and it.driver.id == a_out.driver_id), None)
            if drv is not None:
                driver_assignments.setdefault(drv.id, (drv, []))[1].append(a_out)

    for drv, drv_items in driver_assignments.values():
        stop_summary = "; ".join(
            f"{it.order_code} on {it.reg_number} (est. arrival {it.projected_arrival_soc_pct:.1f}% SoC)"
            for it in drv_items[:3]
        )
        extra_count = len(drv_items) - 3
        suffix = f" (+{extra_count} more)" if extra_count > 0 else ""
        dispatch_bot_notifications(
            db,
            message=f"Dispatch Run #{opt_run.id}: Assigned {stop_summary}{suffix}.",
            event_type="ASSIGNMENT",
            user=drv,
            extra_payload={"optimization_run_id": opt_run.id, "delivery_count": len(drv_items)},
        )

    for cs, cs_out in zip(plan.charging_sessions, session_outs):
        drv = cs.vehicle.assigned_driver
        if drv is not None:
            dispatch_bot_notifications(
                db,
                message=(
                    f"Charging slot reminder: {cs_out.reg_number} at {cs_out.station_name} "
                    f"Bay #{cs_out.port_no} ({cs_out.start_soc_pct:.0f}% -> {cs_out.target_soc_pct:.0f}% SoC, "
                    f"{cs_out.charging_strategy.value}, start {cs_out.start_time.strftime('%H:%M')} UTC)."
                ),
                event_type="CHARGING_REMINDER",
                user=drv,
                extra_payload={"charging_session_id": cs_out.id, "station_id": cs_out.station_id},
            )

    # Emit actionable Alerts (unserved deliveries, disabled station impact, low post-trip SoC)
    created_alerts: list[Alert] = []
    for unserved in plan.unserved_deliveries:
        unserved_deliv = db.get(Delivery, unserved["delivery_id"])
        auto_delayed_note = ""
        if (
            unserved_deliv is not None
            and "reserve SoC" in str(unserved.get("reason", ""))
        ):
            unserved_deliv.status = DeliveryStatus.DELAYED
            cand_veh = next(
                (v for v in all_vehicles if v.max_payload_kg >= unserved_deliv.payload_kg),
                None,
            )
            if cand_veh is not None:
                try:
                    bundle = get_or_train_model_bundle(db=db)
                    vec, _, _, _ = build_feature_vector(
                        current_soc_pct=cand_veh.current_soc_pct,
                        min_reserve_soc_pct=cand_veh.min_reserve_soc_pct,
                        soh_pct=cand_veh.soh_pct,
                        battery_capacity_kwh=cand_veh.battery_capacity_kwh,
                        base_wh_per_km=cand_veh.base_wh_per_km,
                        max_payload_kg=cand_veh.max_payload_kg,
                        distance_km=unserved_deliv.distance_km,
                        payload_kg=unserved_deliv.payload_kg,
                        elevation_gain_m=unserved_deliv.elevation_gain_m,
                        load_factor=settings.energy_load_factor,
                        grade_factor=settings.energy_grade_factor,
                    )
                    prob = float(bundle["model"].predict_proba(vec)[0, 1])
                    if prob >= DEFAULT_DELAY_THRESHOLD or cand_veh.current_soc_pct <= cand_veh.min_reserve_soc_pct:
                        auto_delayed_note = f" [Auto-DELAYED by ML Charge Guard ({prob * 100:.0f}% delay risk)]"
                except Exception:
                    pass
        al = Alert(
            severity=AlertSeverity.WARNING,
            message=(
                f"Optimization Run #{opt_run.id}: {unserved['order_code']} unserved — "
                f"{unserved['reason']}.{auto_delayed_note}"
            ),
            delivery_id=unserved["delivery_id"],
            timestamp=ref_time,
        )
        db.add(al)
        db.flush()
        created_alerts.append(al)
        dispatch_bot_notifications(
            db,
            message=al.message,
            event_type="INFEASIBLE_DELIVERY",
            alert_id=al.id,
            extra_payload={"delivery_id": unserved["delivery_id"], "order_code": unserved["order_code"]},
            include_dashboard=True,
        )

    if disabled_ids:
        al = Alert(
            severity=AlertSeverity.INFO,
            message=f"What-if simulation #{opt_run.id} excluded station IDs {sorted(disabled_ids)}.",
            timestamp=ref_time,
        )
        db.add(al)
        created_alerts.append(al)

    if not stations:
        al = Alert(
            severity=AlertSeverity.CRITICAL,
            message=f"Optimization Run #{opt_run.id}: All charging stations offline/disabled; no charging scheduled.",
            timestamp=ref_time,
        )
        db.add(al)
        created_alerts.append(al)

    db.flush()

    delta = OptimizationDelta(
        energy_saved_kwh=round(baseline_metrics.total_kwh - plan.metrics.total_kwh, 2),
        cost_saved_inr=round(baseline_metrics.cost_inr - plan.metrics.cost_inr, 2),
        peak_kw_reduced=round(baseline_metrics.peak_kw - plan.metrics.peak_kw, 2),
        missed_windows_reduced=baseline_metrics.missed_windows - plan.metrics.missed_windows,
        degradation_score_reduced=round(
            baseline_metrics.degradation_score - plan.metrics.degradation_score, 2
        ),
    )

    run_out = OptimizationRunOut(
        id=opt_run.id,
        timestamp=opt_run.timestamp,
        baseline=baseline_metrics,
        optimized=plan.metrics,
        delta=delta,
        is_estimated=True,
    )

    alert_outs = [
        AlertOut(
            id=a.id,
            severity=a.severity,
            message=a.message,
            vehicle_id=a.vehicle_id,
            delivery_id=a.delivery_id,
            is_acknowledged=a.is_acknowledged,
            timestamp=a.timestamp,
        )
        for a in created_alerts
    ]

    db.commit()

    return OptimizeResponse(
        optimization_run=run_out,
        assignments=assignment_outs,
        unserved_deliveries=plan.unserved_deliveries,
        charging_sessions=session_outs,
        alerts_created=alert_outs,
        solver_backend=plan.solver_backend,
        weights_used=weights,
        is_estimated=True,
    )


def build_dashboard_summary(db: Session) -> DashboardSummaryOut:
    """Aggregate live Command Center state from database tables (zero hardcoded metrics)."""
    vehicles = db.scalars(select(Vehicle).order_by(Vehicle.id.asc())).all()
    deliveries = db.scalars(select(Delivery)).all()
    stations = {s.id: s for s in db.scalars(select(ChargingStation)).all()}
    drivers = {u.id: u for u in db.scalars(select(User)).all()}

    fleet_counts = {
        "total_vehicles": len(vehicles),
        "available": sum(1 for v in vehicles if v.status == VehicleStatus.AVAILABLE),
        "on_trip": sum(1 for v in vehicles if v.status == VehicleStatus.ON_TRIP),
        "charging": sum(1 for v in vehicles if v.status == VehicleStatus.CHARGING),
        "maintenance": sum(1 for v in vehicles if v.status == VehicleStatus.MAINTENANCE),
        "offline_cached": sum(1 for v in vehicles if v.sync_state == SyncState.OFFLINE_CACHED),
        "simulated_count": sum(1 for v in vehicles if v.data_source == DataSource.SIMULATED),
        "device_count": sum(1 for v in vehicles if v.data_source == DataSource.DEVICE),
    }

    delivery_counts = {
        "total": len(deliveries),
        "pending": sum(1 for d in deliveries if d.status == DeliveryStatus.PENDING),
        "assigned": sum(1 for d in deliveries if d.status == DeliveryStatus.ASSIGNED),
        "in_progress": sum(
            1 for d in deliveries if d.status in (DeliveryStatus.ACCEPTED, DeliveryStatus.IN_PROGRESS)
        ),
        "completed": sum(1 for d in deliveries if d.status == DeliveryStatus.COMPLETED),
        "delayed": sum(1 for d in deliveries if d.status == DeliveryStatus.DELAYED),
        "urgent_pending": sum(
            1
            for d in deliveries
            if d.priority == DeliveryPriority.URGENT
            and d.status in (DeliveryStatus.PENDING, DeliveryStatus.ASSIGNED)
        ),
    }

    latest_run = db.scalar(select(OptimizationRun).order_by(OptimizationRun.id.desc()).limit(1))
    latest_opt_out: Optional[OptimizationRunOut] = None
    latest_assignments: list[AssignmentOut] = []

    if latest_run is not None:
        base_m = ComparisonMetrics(
            total_kwh=latest_run.baseline_total_kwh,
            cost_inr=latest_run.baseline_cost_inr,
            peak_kw=latest_run.baseline_peak_kw,
            missed_windows=latest_run.baseline_missed_windows,
            degradation_score=latest_run.baseline_degradation_score,
        )
        opt_m = ComparisonMetrics(
            total_kwh=latest_run.optimized_total_kwh,
            cost_inr=latest_run.optimized_cost_inr,
            peak_kw=latest_run.optimized_peak_kw,
            missed_windows=latest_run.optimized_missed_windows,
            degradation_score=latest_run.optimized_degradation_score,
        )
        latest_opt_out = OptimizationRunOut(
            id=latest_run.id,
            timestamp=latest_run.timestamp,
            baseline=base_m,
            optimized=opt_m,
            delta=OptimizationDelta(
                energy_saved_kwh=round(base_m.total_kwh - opt_m.total_kwh, 2),
                cost_saved_inr=round(base_m.cost_inr - opt_m.cost_inr, 2),
                peak_kw_reduced=round(base_m.peak_kw - opt_m.peak_kw, 2),
                missed_windows_reduced=base_m.missed_windows - opt_m.missed_windows,
                degradation_score_reduced=round(
                    base_m.degradation_score - opt_m.degradation_score, 2
                ),
            ),
            is_estimated=latest_run.is_estimated,
        )

        veh_map = {v.id: v for v in vehicles}
        del_map = {d.id: d for d in deliveries}
        db_assigns = db.scalars(
            select(Assignment).where(Assignment.optimization_run_id == latest_run.id).order_by(Assignment.id.asc())
        ).all()
        for a in db_assigns:
            veh = veh_map.get(a.vehicle_id)
            deliv = del_map.get(a.delivery_id)
            drv = drivers.get(a.driver_id) if a.driver_id else None
            latest_assignments.append(
                AssignmentOut(
                    id=a.id,
                    optimization_run_id=a.optimization_run_id,
                    delivery_id=a.delivery_id,
                    order_code=deliv.order_code if deliv else f"DEL-{a.delivery_id}",
                    vehicle_id=a.vehicle_id,
                    reg_number=veh.reg_number if veh else f"EV-{a.vehicle_id}",
                    driver_id=a.driver_id,
                    driver_name=drv.name if drv else None,
                    estimated_kwh=a.estimated_kwh,
                    projected_arrival_soc_pct=a.projected_arrival_soc_pct,
                    estimated_cost_inr=a.estimated_cost_inr,
                    degradation_score=a.degradation_score,
                    reason_text=a.reason_text,
                    rejected_alternatives_json=a.rejected_alternatives_json,
                    is_estimated=a.is_estimated,
                )
            )

    # Build 24h hourly charger load timeline from ACTIVE + SCHEDULED ChargingSessions
    sessions = db.scalars(
        select(ChargingSession).where(
            ChargingSession.status.in_([ChargingSessionStatus.ACTIVE, ChargingSessionStatus.SCHEDULED])
        )
    ).all()
    anchor = (
        _ensure_utc(latest_run.timestamp).replace(minute=0, second=0, microsecond=0)
        if latest_run is not None
        else datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    )
    depot_cap_kw = sum(
        s.site_grid_cap_kw
        for s in stations.values()
        if s.charger_type == ChargerType.AC and s.status != StationStatus.OFFLINE
    ) or sum(s.site_grid_cap_kw for s in stations.values() if s.status != StationStatus.OFFLINE)
    base_peak_ref = latest_run.baseline_peak_kw if latest_run is not None else 0.0

    timeline: list[ChargerLoadSlot] = []
    for hour_idx in range(24):
        slot_start = anchor + timedelta(hours=hour_idx)
        slot_end = slot_start + timedelta(hours=1)
        ac_kw = 0.0
        dc_kw = 0.0
        stn_loads: dict[str, float] = {}
        for sess in sessions:
            s_start = _ensure_utc(sess.start_time)
            s_end = _ensure_utc(sess.end_time)
            overlap_start = max(slot_start, s_start)
            overlap_end = min(slot_end, s_end)
            if overlap_end <= overlap_start:
                continue
            dur_h = max((s_end - s_start).total_seconds() / 3600.0, 0.1)
            avg_kw = sess.planned_kwh / dur_h
            stn = stations.get(sess.station_id)
            stn_name = stn.name if stn else f"Station-{sess.station_id}"
            stn_loads[stn_name] = round(stn_loads.get(stn_name, 0.0) + avg_kw, 2)
            if stn and stn.charger_type == ChargerType.DC:
                dc_kw += avg_kw
            else:
                ac_kw += avg_kw

        timeline.append(
            ChargerLoadSlot(
                slot_start=slot_start,
                slot_end=slot_end,
                slot_label=slot_start.astimezone(IST_TZ).strftime("%H:%M IST"),
                total_kw=round(ac_kw + dc_kw, 2),
                ac_kw=round(ac_kw, 2),
                dc_kw=round(dc_kw, 2),
                baseline_peak_kw=round(base_peak_ref, 2),
                site_grid_cap_kw=round(depot_cap_kw, 2),
                station_loads=stn_loads,
            )
        )

    alerts = db.scalars(
        select(Alert)
        .where(Alert.is_acknowledged.is_(False))
        .order_by(Alert.timestamp.desc(), Alert.id.desc())
        .limit(25)
    ).all()
    active_alerts = [
        AlertOut(
            id=al.id,
            severity=al.severity,
            message=al.message,
            vehicle_id=al.vehicle_id,
            delivery_id=al.delivery_id,
            is_acknowledged=al.is_acknowledged,
            timestamp=al.timestamp,
        )
        for al in alerts
    ]

    offline_vehicles = []
    for v in vehicles:
        if v.sync_state == SyncState.OFFLINE_CACHED:
            drv = drivers.get(v.assigned_driver_id) if v.assigned_driver_id else None
            offline_vehicles.append(
                {
                    "id": v.id,
                    "reg_number": v.reg_number,
                    "model": v.model,
                    "current_soc_pct": v.current_soc_pct,
                    "last_seen_at": v.last_seen_at,
                    "data_source": v.data_source.value,
                    "sync_state": v.sync_state.value,
                    "driver_id": drv.id if drv else None,
                    "driver_name": drv.name if drv else "Unassigned",
                    "driver_phone": drv.phone if drv else None,
                }
            )

    return DashboardSummaryOut(
        fleet_counts=fleet_counts,
        delivery_counts=delivery_counts,
        latest_optimization=latest_opt_out,
        charger_load_timeline=timeline,
        active_alerts=active_alerts,
        offline_cached_vehicles=offline_vehicles,
        latest_assignments=latest_assignments,
        data_disclosure={
            "simulated_vehicles": fleet_counts["simulated_count"],
            "real_device_vehicles": fleet_counts["device_count"],
            "estimated_metrics_note": (
                "Energy consumption, ToU cost, and battery degradation scores are model estimates; "
                "simulated telemetry is labeled SIMULATED vs. real device DEVICE."
            ),
        },
    )
