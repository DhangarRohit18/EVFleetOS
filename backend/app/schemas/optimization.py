"""Pydantic schemas for optimization, dashboard summary, and route matrix APIs."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.db.enums import (
    AlertSeverity,
    ChargingSessionStatus,
    ChargingStrategy,
    DataSource,
)


class ObjectiveWeightsInput(BaseModel):
    w1_energy_cost: Optional[float] = Field(default=None, ge=0, le=1000)
    w2_degradation: Optional[float] = Field(default=None, ge=0, le=1000)
    w3_peak_power: Optional[float] = Field(default=None, ge=0, le=1000)
    w4_late_penalty: Optional[float] = Field(default=None, ge=0, le=10000)


class OptimizeRequest(BaseModel):
    disabled_station_ids: list[int] = Field(default_factory=list)
    peak_tariff_multiplier: float = Field(default=1.0, ge=0.1, le=10.0)
    urgent_delivery_ids: list[int] = Field(default_factory=list)
    weights: Optional[ObjectiveWeightsInput] = None
    reference_time: Optional[datetime] = None
    idempotency_key: Optional[str] = None


class AssignmentOut(BaseModel):
    id: Optional[int] = None
    optimization_run_id: Optional[int] = None
    delivery_id: int
    order_code: str
    vehicle_id: int
    reg_number: str
    driver_id: Optional[int] = None
    driver_name: Optional[str] = None
    estimated_kwh: float
    projected_arrival_soc_pct: float
    estimated_cost_inr: float
    degradation_score: float
    reason_text: str
    rejected_alternatives_json: list[dict[str, Any]]
    is_estimated: bool = True


class ChargingSessionOut(BaseModel):
    id: Optional[int] = None
    vehicle_id: int
    reg_number: str
    station_id: int
    station_name: str
    port_no: int
    start_time: datetime
    end_time: datetime
    start_soc_pct: float
    target_soc_pct: float
    planned_kwh: float
    estimated_cost_inr: float
    charging_strategy: ChargingStrategy
    status: ChargingSessionStatus
    data_source: DataSource
    is_estimated: bool = True


class ComparisonMetrics(BaseModel):
    total_kwh: float
    cost_inr: float
    peak_kw: float
    missed_windows: int
    degradation_score: float


class OptimizationDelta(BaseModel):
    energy_saved_kwh: float
    cost_saved_inr: float
    peak_kw_reduced: float
    missed_windows_reduced: int
    degradation_score_reduced: float
    is_estimated: bool = True
    estimation_note: str = (
        "Model-estimated projections comparing naive baseline vs. optimized plan; "
        "not measured hardware consumption or physical battery wear."
    )


class OptimizationRunOut(BaseModel):
    id: int
    timestamp: datetime
    baseline: ComparisonMetrics
    optimized: ComparisonMetrics
    delta: OptimizationDelta
    is_estimated: bool = True


class AlertOut(BaseModel):
    id: int
    severity: AlertSeverity
    message: str
    vehicle_id: Optional[int] = None
    delivery_id: Optional[int] = None
    is_acknowledged: bool
    timestamp: datetime


class OptimizeResponse(BaseModel):
    optimization_run: OptimizationRunOut
    assignments: list[AssignmentOut]
    unserved_deliveries: list[dict[str, Any]]
    charging_sessions: list[ChargingSessionOut]
    alerts_created: list[AlertOut]
    solver_backend: str
    weights_used: dict[str, float]
    is_estimated: bool = True
    estimation_disclaimer: str = (
        "All energy, tariff cost, and battery degradation metrics are model-based estimates "
        "using vehicle parameters and simulated/cached telemetry."
    )


class ChargerLoadSlot(BaseModel):
    slot_start: datetime
    slot_end: datetime
    slot_label: str
    total_kw: float
    ac_kw: float
    dc_kw: float
    baseline_peak_kw: float = 0.0
    site_grid_cap_kw: float = 0.0
    station_loads: dict[str, float]


class DashboardSummaryOut(BaseModel):
    fleet_counts: dict[str, int]
    delivery_counts: dict[str, int]
    latest_optimization: Optional[OptimizationRunOut] = None
    charger_load_timeline: list[ChargerLoadSlot]
    active_alerts: list[AlertOut]
    offline_cached_vehicles: list[dict[str, Any]]
    latest_assignments: list[AssignmentOut]
    data_disclosure: dict[str, Any]


class RouteMatrixQueryOut(BaseModel):
    origin_id: str
    dest_id: str
    distance_km: float
    duration_min: float
    elevation_gain_m: float
    polyline_json: list[list[float]]
    source: str
