"""Input-Processing-Output (IPO) SQLAlchemy ORM models for EV FleetOS."""

from datetime import datetime, timezone
from enum import Enum as PyEnum
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.enums import (
    AlertSeverity,
    ChargerType,
    ChargingSessionStatus,
    ChargingStrategy,
    DataSource,
    DeliveryPriority,
    DeliveryStatus,
    NotificationChannel,
    NotificationStatus,
    SourceChannel,
    StationStatus,
    SyncEventType,
    SyncState,
    SyncStatus,
    UserRole,
    VehicleStatus,
)


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _str_enum(enum_cls: type[PyEnum]) -> SAEnum:
    """Portable string-backed Enum compatible with both SQLite and PostgreSQL."""
    return SAEnum(
        enum_cls,
        native_enum=False,
        length=32,
        validate_strings=True,
    )


class User(Base):
    """Fleet personnel across control center, drivers, and operations."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(_str_enum(UserRole), index=True, nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    whatsapp_jid: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    telegram_chat_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    assigned_vehicles: Mapped[list["Vehicle"]] = relationship(
        back_populates="assigned_driver",
        foreign_keys="Vehicle.assigned_driver_id",
    )
    assigned_deliveries: Mapped[list["Delivery"]] = relationship(
        back_populates="assigned_driver",
        foreign_keys="Delivery.assigned_driver_id",
    )


class Vehicle(Base):
    """Heterogeneous EV fleet inventory and latest telemetry/sync state."""

    __tablename__ = "vehicles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reg_number: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    battery_capacity_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    current_soc_pct: Mapped[float] = mapped_column(Float, nullable=False)
    soh_pct: Mapped[float] = mapped_column(Float, nullable=False)
    base_wh_per_km: Mapped[float] = mapped_column(Float, nullable=False)
    min_reserve_soc_pct: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    max_payload_kg: Mapped[float] = mapped_column(Float, nullable=False)
    max_ac_kw: Mapped[float] = mapped_column(Float, nullable=False)
    max_dc_kw: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[VehicleStatus] = mapped_column(
        _str_enum(VehicleStatus), default=VehicleStatus.AVAILABLE, index=True, nullable=False
    )
    last_lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    last_lng: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    assigned_driver_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    data_source: Mapped[DataSource] = mapped_column(
        _str_enum(DataSource), default=DataSource.SIMULATED, nullable=False
    )
    sync_state: Mapped[SyncState] = mapped_column(
        _str_enum(SyncState), default=SyncState.LIVE, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    assigned_driver: Mapped[Optional["User"]] = relationship(
        back_populates="assigned_vehicles",
        foreign_keys=[assigned_driver_id],
    )
    deliveries: Mapped[list["Delivery"]] = relationship(
        back_populates="assigned_vehicle",
        foreign_keys="Delivery.assigned_vehicle_id",
    )
    charging_sessions: Mapped[list["ChargingSession"]] = relationship(back_populates="vehicle")


class Delivery(Base):
    """Delivery orders with spatial coordinates, payload, and time windows."""

    __tablename__ = "deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_code: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    pickup_address: Mapped[str] = mapped_column(String(255), nullable=False)
    pickup_lat: Mapped[float] = mapped_column(Float, nullable=False)
    pickup_lng: Mapped[float] = mapped_column(Float, nullable=False)
    drop_address: Mapped[str] = mapped_column(String(255), nullable=False)
    drop_lat: Mapped[float] = mapped_column(Float, nullable=False)
    drop_lng: Mapped[float] = mapped_column(Float, nullable=False)
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    est_duration_min: Mapped[float] = mapped_column(Float, nullable=False)
    elevation_gain_m: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    payload_kg: Mapped[float] = mapped_column(Float, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    priority: Mapped[DeliveryPriority] = mapped_column(
        _str_enum(DeliveryPriority), default=DeliveryPriority.NORMAL, index=True, nullable=False
    )
    status: Mapped[DeliveryStatus] = mapped_column(
        _str_enum(DeliveryStatus), default=DeliveryStatus.PENDING, index=True, nullable=False
    )
    assigned_vehicle_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vehicles.id", ondelete="SET NULL"), index=True, nullable=True
    )
    assigned_driver_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    source_channel: Mapped[SourceChannel] = mapped_column(
        _str_enum(SourceChannel), default=SourceChannel.DASHBOARD, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    assigned_vehicle: Mapped[Optional["Vehicle"]] = relationship(
        back_populates="deliveries",
        foreign_keys=[assigned_vehicle_id],
    )
    assigned_driver: Mapped[Optional["User"]] = relationship(
        back_populates="assigned_deliveries",
        foreign_keys=[assigned_driver_id],
    )


class ChargingStation(Base):
    """Depot AC hubs and public DC fast-charging infrastructure with ToU tariffs."""

    __tablename__ = "charging_stations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    address: Mapped[str] = mapped_column(String(255), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    total_ports: Mapped[int] = mapped_column(Integer, nullable=False)
    available_ports: Mapped[int] = mapped_column(Integer, nullable=False)
    charger_type: Mapped[ChargerType] = mapped_column(_str_enum(ChargerType), nullable=False)
    max_power_kw: Mapped[float] = mapped_column(Float, nullable=False)
    site_grid_cap_kw: Mapped[float] = mapped_column(Float, nullable=False)
    tariff_schedule_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[StationStatus] = mapped_column(
        _str_enum(StationStatus), default=StationStatus.ONLINE, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    charging_sessions: Mapped[list["ChargingSession"]] = relationship(back_populates="station")


class RouteMatrix(Base):
    """Preloaded spatial route distances, durations, elevation gains, and polylines."""

    __tablename__ = "route_matrix"
    __table_args__ = (UniqueConstraint("origin_id", "dest_id", name="uq_route_matrix_origin_dest"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    dest_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    duration_min: Mapped[float] = mapped_column(Float, nullable=False)
    elevation_gain_m: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    polyline_json: Mapped[list[list[float]]] = mapped_column(JSON, nullable=False)


class OptimizationRun(Base):
    """Audit record comparing baseline dispatch vs energy/degradation-aware optimization."""

    __tablename__ = "optimization_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    triggered_by_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    baseline_total_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_cost_inr: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_peak_kw: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_missed_windows: Mapped[int] = mapped_column(Integer, nullable=False)
    baseline_degradation_score: Mapped[float] = mapped_column(Float, nullable=False)
    optimized_total_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    optimized_cost_inr: Mapped[float] = mapped_column(Float, nullable=False)
    optimized_peak_kw: Mapped[float] = mapped_column(Float, nullable=False)
    optimized_missed_windows: Mapped[int] = mapped_column(Integer, nullable=False)
    optimized_degradation_score: Mapped[float] = mapped_column(Float, nullable=False)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    assignments: Mapped[list["Assignment"]] = relationship(back_populates="optimization_run")


class Assignment(Base):
    """Explainable optimization outputs linking deliveries to EVs and drivers."""

    __tablename__ = "assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    optimization_run_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("optimization_runs.id", ondelete="SET NULL"), index=True, nullable=True
    )
    delivery_id: Mapped[int] = mapped_column(
        ForeignKey("deliveries.id", ondelete="CASCADE"), index=True, nullable=False
    )
    vehicle_id: Mapped[int] = mapped_column(
        ForeignKey("vehicles.id", ondelete="CASCADE"), index=True, nullable=False
    )
    driver_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    estimated_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    projected_arrival_soc_pct: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, nullable=False)
    degradation_score: Mapped[float] = mapped_column(Float, nullable=False)
    reason_text: Mapped[str] = mapped_column(Text, nullable=False)
    rejected_alternatives_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    optimization_run: Mapped[Optional["OptimizationRun"]] = relationship(back_populates="assignments")


class ChargingSession(Base):
    """Planned or active EV charging windows aligned with ToU tariff & grid caps."""

    __tablename__ = "charging_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vehicle_id: Mapped[int] = mapped_column(
        ForeignKey("vehicles.id", ondelete="CASCADE"), index=True, nullable=False
    )
    station_id: Mapped[int] = mapped_column(
        ForeignKey("charging_stations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    port_no: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    start_soc_pct: Mapped[float] = mapped_column(Float, nullable=False)
    target_soc_pct: Mapped[float] = mapped_column(Float, nullable=False)
    planned_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, nullable=False)
    charging_strategy: Mapped[ChargingStrategy] = mapped_column(
        _str_enum(ChargingStrategy), nullable=False
    )
    status: Mapped[ChargingSessionStatus] = mapped_column(
        _str_enum(ChargingSessionStatus), default=ChargingSessionStatus.SCHEDULED, nullable=False
    )
    data_source: Mapped[DataSource] = mapped_column(
        _str_enum(DataSource), default=DataSource.SIMULATED, nullable=False
    )
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="charging_sessions")
    station: Mapped["ChargingStation"] = relationship(back_populates="charging_sessions")


class SyncEvent(Base):
    """Idempotent audit log of offline-capable driver and client mutations."""

    __tablename__ = "sync_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(36), unique=True, index=True, nullable=False)
    event_type: Mapped[SyncEventType] = mapped_column(_str_enum(SyncEventType), nullable=False)
    vehicle_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vehicles.id", ondelete="SET NULL"), index=True, nullable=True
    )
    driver_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    delivery_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("deliveries.id", ondelete="SET NULL"), index=True, nullable=True
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    device_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    was_offline_queued: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sync_status: Mapped[SyncStatus] = mapped_column(
        _str_enum(SyncStatus), default=SyncStatus.APPLIED, nullable=False
    )


class Alert(Base):
    """Fleet operational alerts (low SoC, tight window, grid cap, sync conflict)."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    severity: Mapped[AlertSeverity] = mapped_column(_str_enum(AlertSeverity), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    vehicle_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vehicles.id", ondelete="SET NULL"), index=True, nullable=True
    )
    delivery_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("deliveries.id", ondelete="SET NULL"), index=True, nullable=True
    )
    is_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class NotificationLog(Base):
    """Cross-channel notification delivery log (Dashboard, WhatsApp, Telegram)."""

    __tablename__ = "notification_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("alerts.id", ondelete="SET NULL"), index=True, nullable=True
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    channel: Mapped[NotificationChannel] = mapped_column(
        _str_enum(NotificationChannel), index=True, nullable=False
    )
    recipient: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_status: Mapped[NotificationStatus] = mapped_column(
        _str_enum(NotificationStatus), default=NotificationStatus.PENDING, nullable=False
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class WhatsAppIdentityAlias(Base):
    """Maps WhatsApp Linked IDs (@lid) to canonical @s.whatsapp.net accounts without duplicating users."""

    __tablename__ = "whatsapp_identity_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    lid_jid: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    canonical_jid: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class MlChargeEvaluation(Base):
    """Audit log of trained ML Charge-Delay Guard inferences and automatic DELAY decisions."""

    __tablename__ = "ml_charge_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vehicle_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vehicles.id", ondelete="SET NULL"), index=True, nullable=True
    )
    delivery_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("deliveries.id", ondelete="SET NULL"), index=True, nullable=True
    )
    trigger_source: Mapped[str] = mapped_column(String(40), nullable=False)
    should_delay: Mapped[bool] = mapped_column(Boolean, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    delay_probability: Mapped[float] = mapped_column(Float, nullable=False)
    projected_arrival_soc_pct: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_trip_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    recommended_delay_min: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recommended_station_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_text: Mapped[str] = mapped_column(Text, nullable=False)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
