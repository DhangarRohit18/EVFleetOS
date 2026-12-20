"""Schemas for signed QR passes, online QR scans, offline batch sync, and SMS fallback."""

from datetime import datetime
from typing import Any, Optional, Union

from pydantic import BaseModel, Field

from app.db.enums import AlertSeverity, SyncEventType, SyncStatus


class PublicKeyOut(BaseModel):
    algorithm: str
    key_format: str
    public_key_b64: str
    public_key_pem: str


class QrGenerateOut(BaseModel):
    entity_type: str
    entity_id: str
    payload: dict[str, Any]
    payload_json: str
    qr_png_base64: str
    qr_data_uri: str
    public_key_b64: str


class QrScanRequest(BaseModel):
    qr_payload: Union[dict[str, Any], str]
    action: Optional[SyncEventType] = None
    vehicle_id: Optional[int] = None
    current_soc_pct: Optional[float] = Field(default=None, ge=0, le=100)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    idempotency_key: Optional[str] = None
    device_timestamp: Optional[datetime] = None


class QrScanResponse(BaseModel):
    sync_status: SyncStatus
    event_type: SyncEventType
    verified_payload: dict[str, Any]
    vehicle: Optional[dict[str, Any]] = None
    station: Optional[dict[str, Any]] = None
    delivery_instructions: list[dict[str, Any]] = Field(default_factory=list)
    charging_instructions: Optional[dict[str, Any]] = None
    ml_charge_warnings: list[dict[str, Any]] = Field(default_factory=list)
    idempotency_key: Optional[str] = None


class OfflineSyncEventItem(BaseModel):
    idempotency_key: str
    event_type: SyncEventType
    vehicle_id: Optional[int] = None
    driver_id: Optional[int] = None
    delivery_id: Optional[int] = None
    payload_json: dict[str, Any] = Field(default_factory=dict)
    device_timestamp: datetime


class OfflineSyncBatchRequest(BaseModel):
    events: list[OfflineSyncEventItem] = Field(min_length=1, max_length=200)


class OfflineSyncEventResult(BaseModel):
    idempotency_key: str
    event_type: SyncEventType
    device_timestamp: datetime
    sync_status: SyncStatus
    detail: str
    alert_id: Optional[int] = None


class OfflineSyncBatchResponse(BaseModel):
    processed_count: int
    applied_count: int
    duplicate_ignored_count: int
    conflict_count: int
    notifications_queued: int
    results: list[OfflineSyncEventResult]


class SmsFallbackRequest(BaseModel):
    message: str = Field(min_length=5, max_length=320)
    sender: Optional[str] = None
    idempotency_key: Optional[str] = None


class SmsFallbackResponse(BaseModel):
    parsed: dict[str, Any]
    alert_id: int
    severity: AlertSeverity
    notifications_queued: int
    sync_status: SyncStatus
