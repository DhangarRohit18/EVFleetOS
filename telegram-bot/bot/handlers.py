"""Telegram command handlers backed strictly by FastAPI /backend APIs."""

from __future__ import annotations

import asyncio

from telegram import Update
from telegram.ext import ContextTypes

from bot.backend_client import BackendClient
from bot.config import BotConfig
from bot.formatters import (
    format_alerts,
    format_charging,
    format_daily_report,
    format_deliveries,
    format_fleet_summary,
    format_optimize_result,
    format_start_menu,
    format_vehicles,
)
from bot.security import ensure_authorized


class FleetBotHandlers:
    """Stateless command handlers calling unified /backend REST APIs."""

    def __init__(self, config: BotConfig, client: BackendClient) -> None:
        self.config = config
        self.client = client

    async def start(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        chat_id = update.effective_chat.id if update.effective_chat else 0
        if update.effective_message:
            await update.effective_message.reply_text(format_start_menu(chat_id))

    async def fleet(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        summary = await self.client.get_dashboard_summary()
        if update.effective_message:
            await update.effective_message.reply_text(format_fleet_summary(summary))

    async def vehicles(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        vehicles = await self.client.get_vehicles()
        if update.effective_message:
            await update.effective_message.reply_text(format_vehicles(vehicles))

    async def deliveries(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        deliveries, vehicles = await asyncio.gather(
            self.client.get_deliveries(),
            self.client.get_vehicles(),
        )
        if update.effective_message:
            await update.effective_message.reply_text(format_deliveries(deliveries, vehicles))

    async def charging(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        sessions, stations = await asyncio.gather(
            self.client.get_charging_sessions(),
            self.client.get_stations(),
        )
        if update.effective_message:
            await update.effective_message.reply_text(format_charging(sessions, stations))

    async def alerts(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        summary = await self.client.get_dashboard_summary()
        if update.effective_message:
            await update.effective_message.reply_text(format_alerts(summary))

    async def optimize(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        if update.effective_message:
            await update.effective_message.reply_text("Running OR-Tools fleet optimizer...")
        res = await self.client.run_optimize()
        if update.effective_message:
            await update.effective_message.reply_text(format_optimize_result(res))

    async def report(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await ensure_authorized(update, self.config):
            return
        summary, vehicles, sessions = await asyncio.gather(
            self.client.get_dashboard_summary(),
            self.client.get_vehicles(),
            self.client.get_charging_sessions(),
        )
        if update.effective_message:
            await update.effective_message.reply_text(
                format_daily_report(summary, vehicles, sessions)
            )
