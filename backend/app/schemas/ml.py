"""Pydantic schemas for ML Charge-Delay Guard endpoints and delivery assessments."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class MlFeatureImportance(BaseModel):
    feature: str
    importance: float


class MlChargeGuardEvaluationOut(BaseModel):
    id: Optional[int] = None
    vehicle_id: Optional[int] = None
    delivery_id: Optional[int] = None
    trigger_source: str = "API_PREVIEW"
    should_delay: bool
    decision: str
    delay_probability: float
    ml_probability: float = 0.0
    projected_arrival_soc_pct: float
    estimated_trip_kwh: float
    target_ready_soc_pct: float = 0.0
    required_charge_kwh: float = 0.0
    recommended_delay_min: int = 0
    recommended_station: Optional[dict[str, Any]] = None
    top_risk_factors: list[str] = Field(default_factory=list)
    reason_text: str
    model_version: str
    triggered_by: str = "ML_MODEL"
    is_estimated: bool = True
    created_at: Optional[datetime] = None


class MlTrainRequest(BaseModel):
    samples: int = Field(default=4500, ge=500, le=20000)
    seed: int = Field(default=42)
    include_db: bool = True


class MlPredictRequest(BaseModel):
    vehicle_id: Optional[int] = None
    delivery_id: Optional[int] = None
    # Custom override specs (used when vehicle_id/delivery_id omitted, or overriding live telemetry)
    current_soc_pct: Optional[float] = Field(default=None, ge=0, le=100)
    min_reserve_soc_pct: Optional[float] = Field(default=None, ge=0, le=60)
    soh_pct: Optional[float] = Field(default=None, gt=0, le=100)
    battery_capacity_kwh: Optional[float] = Field(default=None, gt=0, le=500)
    base_wh_per_km: Optional[float] = Field(default=None, gt=0, le=2000)
    max_payload_kg: Optional[float] = Field(default=None, gt=0, le=25000)
    distance_km: Optional[float] = Field(default=None, ge=0, le=2000)
    payload_kg: Optional[float] = Field(default=None, ge=0, le=25000)
    elevation_gain_m: Optional[float] = Field(default=None, ge=0, le=10000)


class MlModelStatusOut(BaseModel):
    model_version: str
    algorithm: str
    delay_threshold: float
    trained_at: str
    training_data_source: str
    is_estimated: bool
    estimation_note: str
    artifact_path: str
    dataset: dict[str, Any]
    metrics: dict[str, Any]
    feature_importances: list[MlFeatureImportance]
    recent_evaluations: list[dict[str, Any]] = Field(default_factory=list)


class MlRangePredictRequest(BaseModel):
    battery_percentage: float = Field(ge=0, le=100)
    speed_kmph: float = Field(default=42.0, gt=0, le=200)
    passengers: int = Field(default=1, ge=0, le=20)
    load_weight_kg: Optional[float] = Field(default=None, ge=0, le=25000)
    battery_capacity_kwh: float = Field(default=30.2, gt=0, le=500)
    motor_efficiency: float = Field(default=92.0, gt=10, le=100)
    tire_health_percent: float = Field(default=85.0, gt=0, le=100)
    battery_health_percent: float = Field(default=92.0, gt=0, le=100)
    road_type: str = Field(default="Urban")
    car_type: str = Field(default="Sedan")
    distance_travelled_km: float = Field(default=45.0, ge=0, le=2000)
    energy_consumed_kwh: float = Field(default=6.5, ge=0, le=500)
    planned_trip_km: Optional[float] = Field(default=None, ge=0, le=2000)


class MlRangePredictOut(BaseModel):
    predicted_range_km: float
    confidence_interval: dict[str, float]
    std_km: float
    battery_status: str
    should_delay: bool
    reason_text: str
    model_version: str = "rf-range-csv5000-v1.0"
    model_metrics: dict[str, Any] = Field(default_factory=dict)
    is_estimated: bool = True
    model_metrics: dict[str, Any]
    model_version: str
    is_estimated: bool = True

