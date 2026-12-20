"""Charging station and driver summary schemas."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.enums import ChargerType, StationStatus, UserRole


class StationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=3, max_length=255)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    total_ports: int = Field(gt=0, le=200)
    available_ports: int = Field(ge=0, le=200)
    charger_type: ChargerType
    max_power_kw: float = Field(gt=0, le=1000)
    site_grid_cap_kw: float = Field(gt=0, le=10000)
    tariff_schedule_json: dict[str, Any]
    status: StationStatus = StationStatus.ONLINE

    idempotency_key: Optional[str] = None
    was_offline_queued: bool = False
    device_timestamp: Optional[datetime] = None

    @model_validator(mode="after")
    def validate_ports(self) -> "StationCreate":
        if self.available_ports > self.total_ports:
            raise ValueError("available_ports cannot exceed total_ports.")
        return self


class StationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    address: str
    lat: float
    lng: float
    total_ports: int
    available_ports: int
    charger_type: ChargerType
    max_power_kw: float
    site_grid_cap_kw: float
    tariff_schedule_json: dict[str, Any]
    status: StationStatus
    created_at: datetime
    updated_at: datetime


class DriverOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    role: UserRole
    phone: Optional[str] = None
    whatsapp_jid: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    is_active: bool
    assigned_vehicle_regs: list[str] = []
    active_deliveries_count: int = 0
