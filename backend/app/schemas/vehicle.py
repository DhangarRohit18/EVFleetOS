"""Vehicle schemas with explicit telemetry source and sync state metadata."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import DataSource, SyncState, VehicleStatus


class VehicleCreate(BaseModel):
    reg_number: str = Field(min_length=3, max_length=32)
    model: str = Field(min_length=2, max_length=120)
    battery_capacity_kwh: float = Field(gt=0, le=500)
    current_soc_pct: float = Field(ge=0, le=100)
    soh_pct: float = Field(gt=0, le=100)
    base_wh_per_km: float = Field(gt=0, le=2000)
    min_reserve_soc_pct: float = Field(default=15.0, ge=0, le=60)
    max_payload_kg: float = Field(gt=0, le=25000)
    max_ac_kw: float = Field(ge=0, le=100)
    max_dc_kw: float = Field(ge=0, le=500)
    status: VehicleStatus = VehicleStatus.AVAILABLE
    last_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    last_lng: Optional[float] = Field(default=None, ge=-180, le=180)
    assigned_driver_id: Optional[int] = None
    last_seen_at: Optional[datetime] = None
    data_source: DataSource = DataSource.SIMULATED
    sync_state: SyncState = SyncState.LIVE

    idempotency_key: Optional[str] = None
    was_offline_queued: bool = False
    device_timestamp: Optional[datetime] = None


class VehicleUpdate(BaseModel):
    model: Optional[str] = Field(default=None, min_length=2, max_length=120)
    current_soc_pct: Optional[float] = Field(default=None, ge=0, le=100)
    soh_pct: Optional[float] = Field(default=None, gt=0, le=100)
    min_reserve_soc_pct: Optional[float] = Field(default=None, ge=0, le=60)
    status: Optional[VehicleStatus] = None
    last_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    last_lng: Optional[float] = Field(default=None, ge=-180, le=180)
    assigned_driver_id: Optional[int] = None
    last_seen_at: Optional[datetime] = None
    data_source: Optional[DataSource] = None
    sync_state: Optional[SyncState] = None

    idempotency_key: Optional[str] = None
    was_offline_queued: bool = False
    device_timestamp: Optional[datetime] = None


class VehicleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reg_number: str
    model: str
    battery_capacity_kwh: float
    current_soc_pct: float
    soh_pct: float
    base_wh_per_km: float
    min_reserve_soc_pct: float
    max_payload_kg: float
    max_ac_kw: float
    max_dc_kw: float
    status: VehicleStatus
    last_lat: Optional[float] = None
    last_lng: Optional[float] = None
    assigned_driver_id: Optional[int] = None
    last_seen_at: Optional[datetime] = None
    data_source: DataSource
    sync_state: SyncState
    created_at: datetime
    updated_at: datetime


class TelemetryPingRequest(BaseModel):
    vehicle_id: Optional[int] = None
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    current_soc_pct: Optional[float] = Field(default=None, ge=0, le=100)
    data_source: DataSource = DataSource.DEVICE
    idempotency_key: Optional[str] = None
