"""Outbound notification queuing and Telegram/WhatsApp bot webhook dispatch."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.enums import NotificationChannel, NotificationStatus
from app.db.models import NotificationLog, User
from app.db.session import SessionLocal


def _post_webhook(url: Optional[str], payload: dict[str, Any]) -> NotificationStatus:
    """Attempt fast webhook delivery if configured in .env; otherwise keep PENDING for bot polling."""
    if not url:
        return NotificationStatus.PENDING
    settings = get_settings()
    headers = {"Content-Type": "application/json"}
    if settings.bot_service_api_key:
        headers["X-Bot-Api-Key"] = settings.bot_service_api_key
    if settings.bot_internal_secret:
        headers["X-Bot-Internal-Secret"] = settings.bot_internal_secret
    try:
        resp = httpx.post(url, json=payload, headers=headers, timeout=2.0)
        if 200 <= resp.status_code < 300:
            return NotificationStatus.SENT
        return NotificationStatus.FAILED
    except Exception:
        return NotificationStatus.PENDING


def _deliver_webhooks_background(jobs: list[tuple[int, str, dict[str, Any]]]) -> None:
    """Send webhook HTTP calls after transaction commit so SQLite locks never block on network I/O."""
    for log_id, url, payload in jobs:
        new_status = _post_webhook(url, payload)
        if new_status != NotificationStatus.PENDING:
            try:
                with SessionLocal() as bg_db:
                    entry = bg_db.get(NotificationLog, log_id)
                    if entry is not None:
                        entry.delivery_status = new_status
                        bg_db.commit()
            except Exception:
                pass


def _schedule_post_commit_webhooks(
    db: Session,
    jobs: list[tuple[NotificationLog, str, dict[str, Any]]],
) -> None:
    if not jobs:
        return
    queue: list[tuple[NotificationLog, str, dict[str, Any]]] = db.info.setdefault("_pending_webhook_jobs", [])
    queue.extend(jobs)

    if db.info.get("_webhook_listener_attached"):
        return
    db.info["_webhook_listener_attached"] = True

    @event.listens_for(db, "after_commit")
    def _on_after_commit(session: Session) -> None:
        pending: list[tuple[NotificationLog, str, dict[str, Any]]] = session.info.pop("_pending_webhook_jobs", [])
        if not pending:
            return
        resolved_jobs = [
            (entry.id, url, payload)
            for entry, url, payload in pending
            if entry.id is not None
        ]
        if resolved_jobs:
            threading.Thread(
                target=_deliver_webhooks_background,
                args=(resolved_jobs,),
                daemon=True,
            ).start()

    @event.listens_for(db, "after_rollback")
    def _on_after_rollback(session: Session) -> None:
        session.info.pop("_pending_webhook_jobs", None)


def dispatch_bot_notifications(
    db: Session,
    *,
    message: str,
    event_type: str,
    alert_id: Optional[int] = None,
    user: Optional[User] = None,
    extra_payload: Optional[dict[str, Any]] = None,
    include_dashboard: bool = False,
) -> list[NotificationLog]:
    """Persist durable NotificationLogs and trigger configured Telegram/WhatsApp webhooks post-commit."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    logs: list[NotificationLog] = []
    webhook_jobs: list[tuple[NotificationLog, str, dict[str, Any]]] = []

    base_payload = {
        "event_type": event_type,
        "message": message,
        "alert_id": alert_id,
        "user_id": user.id if user else None,
        "timestamp": now.isoformat(),
        **(extra_payload or {}),
    }

    if include_dashboard:
        dash_log = NotificationLog(
            alert_id=alert_id,
            user_id=user.id if user else None,
            channel=NotificationChannel.DASHBOARD,
            recipient=user.email if user else "control-center",
            message=message,
            delivery_status=NotificationStatus.SENT,
            timestamp=now,
        )
        db.add(dash_log)
        logs.append(dash_log)

    tg_recipient = user.telegram_chat_id if (user and user.telegram_chat_id) else "fleet-dispatch-tg"
    tg_log = NotificationLog(
        alert_id=alert_id,
        user_id=user.id if user else None,
        channel=NotificationChannel.TELEGRAM,
        recipient=tg_recipient,
        message=message,
        delivery_status=NotificationStatus.PENDING,
        timestamp=now,
    )
    db.add(tg_log)
    logs.append(tg_log)
    if settings.bot_webhook_telegram_url:
        webhook_jobs.append(
            (
                tg_log,
                settings.bot_webhook_telegram_url,
                {**base_payload, "channel": "TELEGRAM", "recipient": tg_recipient},
            )
        )

    wa_recipient = "fleet-dispatch-wa"
    if user is not None:
        if user.whatsapp_jid:
            wa_recipient = user.whatsapp_jid
        elif user.phone:
            digits = "".join(ch for ch in user.phone if ch.isdigit())
            if digits:
                wa_recipient = f"{digits}@s.whatsapp.net"

    wa_log = NotificationLog(
        alert_id=alert_id,
        user_id=user.id if user else None,
        channel=NotificationChannel.WHATSAPP,
        recipient=wa_recipient,
        message=message,
        delivery_status=NotificationStatus.PENDING,
        timestamp=now,
    )
    db.add(wa_log)
    logs.append(wa_log)
    if settings.bot_webhook_whatsapp_url:
        webhook_jobs.append(
            (
                wa_log,
                settings.bot_webhook_whatsapp_url,
                {
                    **base_payload,
                    "channel": "WHATSAPP",
                    "recipient": wa_recipient,
                    "from_backend_webhook": True,
                },
            )
        )

    if webhook_jobs:
        _schedule_post_commit_webhooks(db, webhook_jobs)

    return logs
