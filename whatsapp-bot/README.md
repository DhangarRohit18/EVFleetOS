# EV FleetOS WhatsApp Gateway (`/whatsapp-bot`)

Standalone **single-process** Node.js WhatsApp gateway powered by official **`baileys@7.2.4`** and Node's built-in **`node:sqlite`** (`useSqliteAuthState`).

## Key Safety & Architecture Guarantees
- **Single-process only**: Uses a local PID lockfile (`data/gateway.pid`), rejects `NODE_APP_INSTANCE != 0`, and includes `ecosystem.config.cjs` configured strictly with `instances: 1` and `exec_mode: "fork"`. Never run in PM2 cluster mode or serverless functions.
- **Official Baileys `7.2.4` + `useSqliteAuthState`**: Stores Signal & WhatsApp Web credentials atomically inside `data/baileys-auth.sqlite` using Node's built-in `node:sqlite` driver (`Node >= 22.13`, verified on Node `v24.14.1`).
- **Identity Normalization (`@s.whatsapp.net` & `@lid`)**: Normalizes device-suffixed JIDs and resolves `@lid` identities via Baileys' Signal `lidMapping` store, local `lid-map.sqlite`, and `/bot/whatsapp/bind-lid` + `/bot/users/resolve` so driver sessions and menu states never split across duplicate identities.
- **Secured Live Pairing Server**:
  - `GET /wa/status` & `WS /wa/ws` (secured via `BOT_INTERNAL_SECRET`) broadcast `DISCONNECTED`, `QR_READY` (base64 PNG `qrDataUrl` + raw `qr`), and `CONNECTED`.
  - The React Dashboard's `WhatsAppPairingModal` connects through FastAPI's JWT-protected proxy (`/bot/whatsapp/status` & `/bot/whatsapp/ws`), keeping `BOT_INTERNAL_SECRET` strictly in `.env` files.
  - `POST /wa/send` (secured via `BOT_INTERNAL_SECRET`) delivers FastAPI alerts (`ASSIGNMENT`, `CHARGING_REMINDER`, `LOW_SOC`, `OFFLINE_SYNC_SUMMARY`) and updates `notification_logs`.
- **Reliable Numbered Text Menus & Short Commands** (no brittle unofficial buttons):
  - Drivers: `1` (My Assignment), `2` / `SOC 28`, `3` / `DONE DEL-104`, `4` / `CHARGE`, `5` / `DELAY DEL-104`, `HELP`.
  - Managers/Operators: `1` (`FLEET`), `2` (`ALERTS`), `3` (`OPTIMIZE`), `4` (`VEHICLES`), `5` (`CHARGING`), `HELP`.
- **Anti-Ban Guardrails**: Rejects bulk arrays, group/status/newsletter broadcasts, and non-whitelisted contacts (`WA_WHITELIST_PHONES`); paces outbound messages (`WA_MIN_SEND_INTERVAL_MS`), caps 1-minute bursts (`WA_BURST_MAX_PER_MIN`), and deduplicates repeat alerts (`WA_ALERT_DEDUPE_WINDOW_MS`).

## Setup & Run

```powershell
cd whatsapp-bot
npm install
copy .env.example .env
# Ensure BOT_SERVICE_API_KEY and BOT_INTERNAL_SECRET match backend/.env
npm start
```

Or via PM2 in strict single-process fork mode:

```powershell
pm2 start ecosystem.config.cjs
```

## Tests

```powershell
cd whatsapp-bot
npm test
```
