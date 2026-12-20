"""Domain enums shared by SQLAlchemy models and Pydantic schemas."""

from enum import Enum


class UserRole(str, Enum):
    ADMIN = "ADMIN"
    MANAGER = "MANAGER"
    DRIVER = "DRIVER"
    OPERATOR = "OPERATOR"


class VehicleStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    ON_TRIP = "ON_TRIP"
    CHARGING = "CHARGING"
    MAINTENANCE = "MAINTENANCE"


class DataSource(str, Enum):
    SIMULATED = "SIMULATED"
    DEVICE = "DEVICE"


class SyncState(str, Enum):
    LIVE = "LIVE"
    OFFLINE_CACHED = "OFFLINE_CACHED"


class DeliveryPriority(str, Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    URGENT = "URGENT"


class DeliveryStatus(str, Enum):
    PENDING = "PENDING"
    ASSIGNED = "ASSIGNED"
    ACCEPTED = "ACCEPTED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"


class SourceChannel(str, Enum):
    DASHBOARD = "DASHBOARD"
    EXTENSION = "EXTENSION"
    BOT = "BOT"
    SEED = "SEED"


class ChargerType(str, Enum):
    AC = "AC"
    DC = "DC"


class StationStatus(str, Enum):
    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    MAINTENANCE = "MAINTENANCE"


class ChargingStrategy(str, Enum):
    OFF_PEAK_AC = "OFF_PEAK_AC"
    PARTIAL_DC_TOPUP = "PARTIAL_DC_TOPUP"
    CHARGE_LATE = "CHARGE_LATE"


class ChargingSessionStatus(str, Enum):
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class SyncEventType(str, Enum):
    QR_HANDOVER = "QR_HANDOVER"
    BAY_CHECKIN = "BAY_CHECKIN"
    BAY_CHECKOUT = "BAY_CHECKOUT"
    DELIVERY_STATUS = "DELIVERY_STATUS"
    SOC_UPDATE = "SOC_UPDATE"


class SyncStatus(str, Enum):
    APPLIED = "APPLIED"
    DUPLICATE_IGNORED = "DUPLICATE_IGNORED"
    CONFLICT = "CONFLICT"


class AlertSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class NotificationChannel(str, Enum):
    DASHBOARD = "DASHBOARD"
    WHATSAPP = "WHATSAPP"
    TELEGRAM = "TELEGRAM"


class NotificationStatus(str, Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"
