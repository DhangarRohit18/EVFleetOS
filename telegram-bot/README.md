# EV FleetOS Telegram Manager Bot (`/telegram-bot`)

Built with `python-telegram-bot` (`v22.8`, polling mode — zero ngrok or public webhook required).

## Setup
1. Create a bot token via `@BotFather` in Telegram.
2. Copy `.env.example` to `.env` and fill:
   - `TELEGRAM_BOT_TOKEN=<your_token>`
   - `AUTHORIZED_TELEGRAM_CHAT_IDS=<comma_separated_chat_ids>`
   - `BOT_SERVICE_API_KEY=<matching backend/.env BOT_SERVICE_API_KEY>`
   - Tip: If you don't know your numeric Telegram Chat ID yet, leave `AUTHORIZED_TELEGRAM_CHAT_IDS` blank, start the bot, and send `/start` — the bot safely rejects with your exact Chat ID and never leaks fleet data.
3. Run:
   ```powershell
   cd telegram-bot
   .\.venv\Scripts\python.exe -m bot.main
   ```

## Commands
`/start`, `/fleet`, `/vehicles`, `/deliveries`, `/charging`, `/alerts`, `/optimize`, `/report`.

## Proactive Alerts
A `JobQueue` worker polls `/bot/notifications/pending?channel=TELEGRAM` every 3 seconds, pushes low-SoC, infeasible-delivery, offline-reconnect sync summaries, and conflict alerts to authorized chats, and updates `notification_logs` in `/backend` (`SENT` / `FAILED`).
