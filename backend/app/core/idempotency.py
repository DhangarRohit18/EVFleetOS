"""UUIDv4 idempotency resolution and SyncEvent recording helpers."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.enums import SyncEventType, SyncStatus
from app.db.models import SyncEvent


def resolve_idempotency_key(
    header_key: Optional[str],
    body_key: Optional[str],
) -> Optional[str]:
    """Validate optional UUIDv4 idempotency_key supplied via header or request body."""
    if header_key and body_key and header_key.strip() != body_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Idempotency-Key header and body idempotency_key do not match.",
        )
    raw = (header_key or body_key or "").strip()
    if not raw:
        return None
    try:
        parsed = uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="idempotency_key must be a valid UUIDv4.",
        ) from exc
    if parsed.version != 4:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="idempotency_key must be UUID version 4.",
        )
    return str(parsed)


def compute_request_fingerprint(operation: str, payload: dict[str, Any]) -> str:
    """Create a deterministic SHA-256 fingerprint for idempotency conflict checks."""
    canonical = json.dumps(
        {"operation": operation, "payload": payload},
        sort_keys=True,
        default=lambda v: v.value if hasattr(v, "value") else (v.isoformat() if isinstance(v, datetime) else str(v)),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_existing_idempotency(
    db: Session,
    idempotency_key: Optional[str],
    fingerprint: str,
) -> Optional[SyncEvent]:
    """Return existing SyncEvent if idempotency_key was already applied; raise 409 on payload mismatch."""
    if not idempotency_key:
        return None
    existing = db.scalar(
        select(SyncEvent).where(SyncEvent.idempotency_key == idempotency_key)
    )
    if existing is None:
        return None

    recorded_fp = (existing.payload_json or {}).get("_fingerprint")
    if recorded_fp and recorded_fp != fingerprint:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="idempotency_key was already used with a different request payload.",
        )
    return existing


def record_sync_event(
    db: Session,
    *,
    idempotency_key: str,
    event_type: SyncEventType,
    fingerprint: str,
    payload: dict[str, Any],
    result_entity_type: str,
    result_entity_id: int,
    vehicle_id: Optional[int] = None,
    driver_id: Optional[int] = None,
    delivery_id: Optional[int] = None,
    device_timestamp: Optional[datetime] = None,
    was_offline_queued: bool = False,
) -> SyncEvent:
    """Persist an APPLIED SyncEvent for an idempotent mutation."""
    now = datetime.now(timezone.utc)
    json_safe_payload = json.loads(
        json.dumps(
            {
                **payload,
                "_fingerprint": fingerprint,
                "_entity_type": result_entity_type,
                "_entity_id": result_entity_id,
            },
            default=lambda v: v.value if hasattr(v, "value") else (v.isoformat() if isinstance(v, datetime) else str(v)),
        )
    )
    sync_event = SyncEvent(
        idempotency_key=idempotency_key,
        event_type=event_type,
        vehicle_id=vehicle_id,
        driver_id=driver_id,
        delivery_id=delivery_id,
        payload_json=json_safe_payload,
        device_timestamp=device_timestamp or now,
        received_at=now,
        was_offline_queued=was_offline_queued,
        sync_status=SyncStatus.APPLIED,
    )
    db.add(sync_event)
    return sync_event
