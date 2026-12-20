"""Chat ID authorization guard for Telegram commands."""

from __future__ import annotations

from telegram import Update

from bot.config import BotConfig


async def ensure_authorized(update: Update, config: BotConfig) -> bool:
    """Verify incoming chat ID is listed in AUTHORIZED_TELEGRAM_CHAT_IDS.

    On rejection, replies ONLY with the user's numeric chat ID so admins can whitelist
    via .env without ever leaking fleet data.
    """
    chat = update.effective_chat
    message = update.effective_message
    if chat is None:
        return False

    if chat.id in config.authorized_chat_ids:
        return True

    if message is not None:
        await message.reply_text(
            "Unauthorized Telegram chat.\n"
            f"Your Chat ID: {chat.id}\n"
            "Ask an administrator to add this ID to AUTHORIZED_TELEGRAM_CHAT_IDS in .env."
        )
    return False
