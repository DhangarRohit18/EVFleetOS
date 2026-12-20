"""Endpoints for Ed25519 public key distribution, QR generation, online scanning, offline sync, and SMS fallback."""

from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.crypto import get_ed25519_public_key_info
from app.core.security import get_current_user, require_roles, verify_bot_api_key
from app.db.enums import UserRole
from app.db.models import User
from app.db.session import get_db
from app.schemas.qr_sync import (
    OfflineSyncBatchRequest,
    OfflineSyncBatchResponse,
    PublicKeyOut,
    QrGenerateOut,
    QrScanRequest,
    QrScanResponse,
    SmsFallbackRequest,
    SmsFallbackResponse,
)
from app.services.qr_service import generate_qr_bundle, render_printable_sheet_html
from app.services.sync_service import (
    process_offline_sync_batch,
    process_qr_scan,
    process_sms_fallback,
)

router = APIRouter(tags=["QR Signing & Offline Sync"])


@router.get(
    "/crypto/public-key",
    response_model=PublicKeyOut,
    summary="Expose active Ed25519 public key for offline client verification",
)
def get_public_key() -> PublicKeyOut:
    return PublicKeyOut(**get_ed25519_public_key_info())


@router.get(
    "/qr/generate/{entity_type}/{entity_id}",
    response_model=QrGenerateOut,
    summary="Generate signed Vehicle (VEH) or Charger Bay (BAY) QR PNG + compact JSON payload",
)
def generate_qr(
    entity_type: str,
    entity_id: str,
    port: Optional[int] = Query(default=None, ge=1, le=100),
    ttl_hours: Optional[int] = Query(default=None, ge=1, le=8760),
    output_format: str = Query(default="json", alias="format", pattern="^(json|png)$"),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    out, png_bytes = generate_qr_bundle(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        port=port,
        ttl_hours=ttl_hours,
    )
    if output_format == "png":
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"X-QR-Payload": out.payload_json},
        )
    return out


@router.get(
    "/qr/printable-sheet",
    response_class=HTMLResponse,
    summary="HTML print view containing all signed Vehicle and Charger Bay QRs",
)
def get_printable_qr_sheet(
    db: Session = Depends(get_db),
) -> HTMLResponse:
    html_doc = render_printable_sheet_html(db)
    return HTMLResponse(content=html_doc)


@router.post(
    "/events/qr-scan",
    response_model=QrScanResponse,
    summary="Verify signed QR scan online (DRIVER or OPERATOR) and update vehicle/bay state",
)
def scan_qr_online(
    payload: QrScanRequest,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.DRIVER, UserRole.OPERATOR)),
) -> QrScanResponse:
    result, idem_status = process_qr_scan(
        db,
        payload=payload,
        actor=current_user,
        header_idempotency_key=x_idempotency_key,
    )
    if idem_status:
        response.headers["X-Idempotency-Status"] = idem_status
    return result


@router.post(
    "/sync/events",
    response_model=OfflineSyncBatchResponse,
    summary="Chronological, idempotent offline batch sync from Android driver app",
)
def sync_offline_events(
    payload: OfflineSyncBatchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.DRIVER, UserRole.OPERATOR)),
) -> OfflineSyncBatchResponse:
    return process_offline_sync_batch(db, batch=payload, actor=current_user)


@router.post(
    "/webhooks/sms-fallback",
    response_model=SmsFallbackResponse,
    summary="Parse compact SMS fallback alert (e.g. EVF|EV-01|SOC18|DEL-104|DELAY)",
)
def sms_fallback_webhook(
    payload: SmsFallbackRequest,
    db: Session = Depends(get_db),
    is_bot_key: bool = Depends(verify_bot_api_key),
    authorization: Optional[str] = Header(default=None),
) -> SmsFallbackResponse:
    if not is_bot_key:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Provide valid Bearer JWT or X-Bot-Api-Key header.",
            )
        from app.core.security import decode_access_token

        decode_access_token(authorization.split(" ", 1)[1].strip())
    return process_sms_fallback(db, payload=payload)
