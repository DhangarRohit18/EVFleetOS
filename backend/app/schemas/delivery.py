"""Delivery order schemas."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.enums import DeliveryPriority, DeliveryStatus, SourceChannel
from app.schemas.ml import MlChargeGuardEvaluationOut


class DeliveryCreate(BaseModel):
    order_code: str = Field(min_length=3, max_length=40)
    pickup_address: str = Field(min_length=3, max_length=255)
    pickup_lat: float = Field(ge=-90, le=90)
    pickup_lng: float = Field(ge=-180, le=180)
    drop_address: str = Field(min_length=3, max_length=255)
    drop_lat: float = Field(ge=-90, le=90)
    drop_lng: float = Field(ge=-180, le=180)
    distance_km: float = Field(gt=0, le=2000)
    est_duration_min: float = Field(gt=0, le=2880)
    elevation_gain_m: float = Field(default=0.0, ge=0, le=10000)
    payload_kg: float = Field(gt=0, le=25000)
    window_start: datetime
    window_end: datetime
    priority: DeliveryPriority = DeliveryPriority.NORMAL
    status: DeliveryStatus = DeliveryStatus.PENDING
    assigned_vehicle_id: Optional[int] = None
    assigned_driver_id: Optional[int] = None
    source_channel: SourceChannel = SourceChannel.DASHBOARD

    idempotency_key: Optional[str] = None
    was_offline_queued: bool = False
    device_timestamp: Optional[datetime] = None

    @model_validator(mode="after")
    def validate_time_window(self) -> "DeliveryCreate":
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be strictly after window_start.")
        return self


class DeliveryUpdate(BaseModel):
    priority: Optional[DeliveryPriority] = None
    status: Optional[DeliveryStatus] = None
    assigned_vehicle_id: Optional[int] = None
    assigned_driver_id: Optional[int] = None
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    payload_kg: Optional[float] = Field(default=None, gt=0, le=25000)

    idempotency_key: Optional[str] = None
    was_offline_queued: bool = False
    device_timestamp: Optional[datetime] = None


class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_code: str
    pickup_address: str
    pickup_lat: float
    pickup_lng: float
    drop_address: str
    drop_lat: float
    drop_lng: float
    distance_km: float
    est_duration_min: float
    elevation_gain_m: float
    payload_kg: float
    window_start: datetime
    window_end: datetime
    priority: DeliveryPriority
    status: DeliveryStatus
    assigned_vehicle_id: Optional[int] = None
    assigned_driver_id: Optional[int] = None
    source_channel: SourceChannel
    created_at: datetime
    updated_at: datetime
    ml_charge_assessment: Optional[MlChargeGuardEvaluationOut] = None
