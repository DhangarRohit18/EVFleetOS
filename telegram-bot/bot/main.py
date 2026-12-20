"""Entrypoint for EV FleetOS Telegram Manager Bot (python-telegram-bot v22.8, polling mode)."""

from __future__ import annotations

import logging

from telegram import BotCommand, Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters

from bot.alerts_worker import poll_pending_telegram_alerts
from bot.backend_client import BackendClient
from bot.config import BotConfig, load_bot_config
from bot.handlers import FleetBotHandlers
from bot.security import ensure_authorized

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def _post_init(application: Application) -> None:
    commands = [
        BotCommand("start", "Confirm role and list commands"),
        BotCommand("fleet", "Active, charging, idle & offline driver counts"),
        BotCommand("vehicles", "Fleet SoC % and status list"),
        BotCommand("deliveries", "Active & delayed deliveries"),
        BotCommand("charging", "Charging sessions vs grid cap"),
        BotCommand("alerts", "Unresolved alerts and sync conflicts"),
        BotCommand("optimize", "Trigger OR-Tools optimizer"),
        BotCommand("report", "Daily fleet energy & cost summary"),
    ]
    try:
        await application.bot.set_my_commands(commands)
    except Exception as exc:
        logger.warning("Could not register BotCommands: %s", exc)


def build_application(config: BotConfig) -> Application:
    """Construct the python-telegram-bot v22.8 Application with handlers and JobQueue."""
    if not config.telegram_bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN must be set in telegram-bot/.env before starting the bot."
        )

    app = Application.builder().token(config.telegram_bot_token).post_init(_post_init).build()
    client = BackendClient(config.backend_url, config.bot_service_api_key)
    handlers = FleetBotHandlers(config=config, client=client)

    app.bot_data["config"] = config
    app.bot_data["backend_client"] = client

    app.add_handler(CommandHandler("start", handlers.start))
    app.add_handler(CommandHandler("fleet", handlers.fleet))
    app.add_handler(CommandHandler("vehicles", handlers.vehicles))
    app.add_handler(CommandHandler("deliveries", handlers.deliveries))
    app.add_handler(CommandHandler("charging", handlers.charging))
    app.add_handler(CommandHandler("alerts", handlers.alerts))
    app.add_handler(CommandHandler("optimize", handlers.optimize))
    app.add_handler(CommandHandler("report", handlers.report))

    # Reject non-command messages from unauthorized chat IDs cleanly
    async def _unknown_or_text(update: Update, _context) -> None:
        if not await ensure_authorized(update, config):
            return
        if update.effective_message:
            await update.effective_message.reply_text("Use /start to view available fleet commands.")

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _unknown_or_text))

    if app.job_queue is not None:
        app.job_queue.run_repeating(
            poll_pending_telegram_alerts,
            interval=config.alert_poll_interval_seconds,
            first=2.0,
        )

    return app


def main() -> None:
    config = load_bot_config()
    application = build_application(config)
    logger.info("Starting EV FleetOS Telegram Bot in polling mode (backend=%s)", config.backend_url)
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
