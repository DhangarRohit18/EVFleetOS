"""Proactive outbound Telegram alert worker and DB notification_logs tracker."""

from __future__ import annotations

import logging
from typing import Optional

from telegram import Bot
from telegram.ext import ContextTypes

from bot.backend_client import BackendClient
from bot.config import BotConfig

logger = logging.getLogger(__name__)


async def send_proactive_alert(
    *,
    bot: Bot,
    client: BackendClient,
    authorized_chat_ids: frozenset[int],
    message: str,
    alert_id: Optional[int] = None,
    existing_notification_id: Optional[int] = None,
) -> dict[str, int]:
    """Push an alert message to authorized Telegram managers and record SENT/FAILED in DB."""
    if not authorized_chat_ids:
        logger.warning("No AUTHORIZED_TELEGRAM_CHAT_IDS configured; skipping proactive alert.")
        return {"sent": 0, "failed": 0}

    sent_ids: list[str] = []
    failed_count = 0
    formatted = f"EV FleetOS Alert:\n{message}"

    for chat_id in sorted(authorized_chat_ids):
        try:
            await bot.send_message(chat_id=chat_id, text=formatted)
            sent_ids.append(str(chat_id))
        except Exception as exc:
            failed_count += 1
            logger.error("Failed sending Telegram alert to %s: %s", chat_id, exc)

    status_str = "SENT" if sent_ids else "FAILED"
    recipient_str = ",".join(sent_ids) if sent_ids else "telegram-failed"

    if existing_notification_id is not None:
        await client.ack_notification(
            existing_notification_id,
            delivery_status=status_str,
            recipient=recipient_str,
        )
    else:
        await client.log_sent_notification(
            recipient=recipient_str,
            message=message,
            delivery_status=status_str,
            alert_id=alert_id,
        )

    return {"sent": len(sent_ids), "failed": failed_count}


async def poll_pending_telegram_alerts(context: ContextTypes.DEFAULT_TYPE) -> None:
    """JobQueue callback polling /bot/notifications/pending and delivering via Telegram."""
    config: BotConfig = context.application.bot_data["config"]
    client: BackendClient = context.application.bot_data["backend_client"]

    if not config.authorized_chat_ids:
        return

    try:
        pending = await client.get_pending_telegram_notifications(limit=25)
    except Exception as exc:
        logger.debug("Backend notification poll skipped (%s)", exc)
        return

    for item in pending:
        await send_proactive_alert(
            bot=context.bot,
            client=client,
            authorized_chat_ids=config.authorized_chat_ids,
            message=str(item.get("message", "")),
            alert_id=item.get("alert_id"),
            existing_notification_id=int(item["id"]),
        )
