# EV FleetOS — Live Hackathon Judge Demo & Ops Guide

Unified Architecture: **One FastAPI Backend (`/backend`)** owns all state, SQLite/PostgreSQL persistence, OR-Tools optimization math, Ed25519 QR signatures, and alert/notification logging. Every client (`/dashboard`, `/android-app`, `/extension`, `/telegram-bot`, `/whatsapp-bot`) is a thin, verified I/O layer on top of it.

---

## 0. Pre-Demo Boot & Clean Reset

### Option A — Local Multi-Process Boot (Recommended for Live Laptop + Android Phone Demo)

Ensure per-service `.env` files are configured (copy from each `.env.example`, keeping real secrets strictly inside `.env` files):
- `backend/.env` (`JWT_SECRET_KEY`, `BOT_SERVICE_API_KEY`, `BOT_INTERNAL_SECRET`, `BOT_WEBHOOK_WHATSAPP_URL=http://127.0.0.1:3100/wa/send`)
- `dashboard/.env` (`VITE_API_BASE_URL=http://127.0.0.1:8000`, `VITE_WHATSAPP_BOT_URL=http://127.0.0.1:3100`)
- `telegram-bot/.env` (`TELEGRAM_BOT_TOKEN`, `AUTHORIZED_TELEGRAM_CHAT_IDS`, matching `BOT_SERVICE_API_KEY`)
- `whatsapp-bot/.env` (`BOT_SERVICE_API_KEY`, matching `BOT_INTERNAL_SECRET`, `WA_WHITELIST_PHONES`)

1. **Reset Demo Database** (reseeds **10 EVs, 15 deliveries, 3 stations**, 7 users, 216 route matrix legs):
   ```powershell
   # Windows PowerShell
   .\RESET_DEMO_DATA.ps1
   ```
   ```bash
   # macOS / Linux / Git Bash
   ./RESET_DEMO_DATA.sh
   ```

2. **Start Backend** (`http://127.0.0.1:8000` — use `--host 0.0.0.0` so a physical Android phone on Wi-Fi can reach your laptop LAN IP):
   ```powershell
   cd backend
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```
   Verify Swagger UI: `http://127.0.0.1:8000/docs` and health probe `http://127.0.0.1:8000/health`.

3. **Start Command Center Dashboard** (`http://127.0.0.1:5173`):
   ```powershell
   cd dashboard
   npm run dev -- --host 0.0.0.0 --port 5173
   ```

4. **Start Single-Process WhatsApp Gateway (Baileys v7.2.4 + `node:sqlite`)** (`http://127.0.0.1:3100`):
   ```powershell
   cd whatsapp-bot
   npm start
   ```
   > **Single-Process Rule:** Never run `/whatsapp-bot` in PM2 cluster mode or with `replicas > 1`. Pair once inside **Dashboard → Bot Hub → Pair WhatsApp Baileys Worker** (credentials persist in `whatsapp-bot/data/baileys-auth.sqlite`).

5. **Start Telegram Manager Bot (`python-telegram-bot` v22.8 polling mode)**:
   ```powershell
   cd telegram-bot
   .\.venv\Scripts\python.exe -m bot.main
   ```
   Send `/start` in Telegram; if unauthorized, the bot replies with your numeric `chat_id` so you can whitelist it in `telegram-bot/.env` (`AUTHORIZED_TELEGRAM_CHAT_IDS`).

6. **Load Chrome Extension (`/extension`) & Prep Android App (`/android-app`)**:
   - Chrome → `chrome://extensions` → Enable **Developer mode** → **Load unpacked** → select `EVFleetOS/extension`.
   - Open extension Side Panel → Sign in as `operator@evfleetos.in` / `EvFleet@2026`.
   - Android Studio → Run `/android-app` on phone/emulator → Enter server URL (`http://<LAPTOP_LAN_IP>:8000` on phone, or `http://10.0.2.2:8000` on Android Emulator) → Sign in as `arjun.driver@evfleetos.in` / `EvFleet@2026` → Verify **ONLINE · Synced** green banner & cached Ed25519 public key.
   - Open `http://127.0.0.1:8000/qr/printable-sheet` and print (or keep visible in a separate window) **Vehicle QR `EV-01` (`KA-01-EV-1001`)** and **Bay QR `CS-DEPOT` Port 2**.

### Option B — Full Stack via Docker Compose

```bash
cp .env.example .env
# Fill real JWT_SECRET_KEY, BOT_SERVICE_API_KEY, BOT_INTERNAL_SECRET, TELEGRAM_BOT_TOKEN, AUTHORIZED_TELEGRAM_CHAT_IDS
docker compose up --build -d
docker compose exec backend python -m app.db.seed --reset
```

---

## Live 6-Step Judge Demo Sequence

### Demo Credentials
- **Manager**: `manager@evfleetos.in` / `EvFleet@2026`
- **Operator**: `operator@evfleetos.in` / `EvFleet@2026`
- **Driver (Arjun, EV-01 `KA-01-EV-1001`)**: `arjun.driver@evfleetos.in` / `EvFleet@2026`

*(Optional pre-step if showing `EV-01` (`KA-01-EV-1001`) directly competing against `EV-02` (`KA-01-EV-1002`) for the new urgent order: in Dashboard **Operations Console → Vehicles**, flip `KA-01-EV-1001` status from `ON_TRIP` to `AVAILABLE` so it enters the free OR-Tools pool alongside `KA-01-EV-1002`.)*

---

### Step 1: Capture Urgent Order via Chrome Manifest V3 Extension
1. Open any ERP / spreadsheet / text page in Chrome containing:
   ```text
   URGENT | EXT-901 | Koramangala Depot -> Indiranagar 100ft Rd | 310 kg | 60 min
   ```
2. Highlight that line → Right-click → **Send to EV FleetOS** (or paste into the Side Panel **Order Quick-Capture** box and click **Auto-Fill Fields**).
3. Click **Submit & Check EV Feasibility**.
4. **Show judges**:
   - The extension calls `POST /deliveries` with `source_channel: "EXTENSION"` and `X-Idempotency-Key` (UUIDv4), then immediately runs feasibility/optimization.
   - Side Panel prints the live verdict: assigned EV, estimated arrival SoC %, energy kWh, and explanation.
   - Switching to Dashboard **Deliveries**, click the **Extension Imports** filter pill to highlight `EXT-901` (`EXTENSION` badge).

---

### Step 2: OR-Tools Explainable Optimization & Peak-kW Shaving
1. In the Web Command Center, sign in as `manager@evfleetos.in` (if not already signed in) and click **Run Optimizer** in the **What-If Disruption Simulator** bar.
2. **Show judges**:
   - **Explainable Optimization Drawer** on the right: select the assignment and expand **Why others failed** — point out how higher-SoC/high-SoH vehicles (`KA-01-EV-1001` / `KA-01-EV-1005`) beat low-SoC vehicles like **`KA-01-EV-1002` (32% SoC)** (which would drop dangerously close to/below its 15% reserve) and light vehicles that exceed payload limits.
   - **Top ROI Strip** & **Charging Schedule & Grid Load View (`Recharts`)**: point out Baseline vs. Optimized kWh, INR cost saved, wear score avoided, and **Peak-kW Shaving** (Baseline uncoordinated greedy peak line above Optimized staggered `OFF_PEAK_AC` + `CHARGE_LATE` curve under the `site_grid_cap_kw` ceiling). Emphasize the **Estimated / Simulated** transparency badges.

---

### Step 3: Offline-First Android Driver Workflow in Airplane Mode
1. Before turning off network on Dashboard **Operations Console → Vehicles**, click **`KA-01-EV-1001`**'s `LIVE` sync pill once to simulate lost connectivity (`OFFLINE_CACHED`) — watch **Offline Drivers** badge increment to `1` and the Leaflet marker show a dashed ring.
2. Enable **Airplane Mode** on the Android driver phone (`arjun.driver@evfleetos.in`).
3. Confirm top status bar turns amber: **`OFFLINE · 0 events queued`**.
4. Tap **Scan QR** → scan the printed **Vehicle QR `EV-01`** (`KA-01-EV-1001`):
   - Verified **100% locally offline** against the cached 32-byte Ed25519 public key (no network calls!).
   - Checklist unlocks (`QR Verified ✓`); **`QR_HANDOVER`** queues into Room `outbox_events`.
   - *(Optional wow moment: scan a slightly altered/tampered QR JSON and show immediate red **TAMPERED OR UNTRUSTED QR** block.)*
5. Tap **Override SoC** → set `22` (or run through pending heavy route) to display the **Safe-Range Guard Warning** banner recommending the nearest cached charging station and straight-line distance from Room.
6. Complete **ORD-2026-014** (`Accept` → `Start Trip` → `Arrived` → `Complete` with compressed proof photo/note):
   - Top status bar updates live to **`OFFLINE · 2+ events queued`**.

---

### Step 4: Reconnect Auto-Sync & Cross-Channel Telegram + WhatsApp Push
1. Turn **Airplane Mode OFF** on the Android phone (or tap **Sync Now** to trigger immediately; WorkManager also auto-runs on `NetworkType.CONNECTED`).
2. Wait 2–3 seconds and show all three screens updating simultaneously:
   - **Android App**: Banner turns green **`ONLINE · Synced`**; **Outbox** marks queued items **`SYNCED`** (with duplicate retries ignored via UUIDv4 `idempotency_key`).
   - **Dashboard**: **Offline Drivers** drops back to `0`, `KA-01-EV-1001` flips from **`OFFLINE_CACHED`** to **`LIVE`** (with **`DEVICE`** telemetry badge), `ORD-2026-014` flips to **`COMPLETED`**, and **QR Control Center → Audit Log** displays `DELAYED_OFFLINE_SYNC` rows (`was_offline_queued=true`).
   - **Telegram & WhatsApp**: Both push the consolidated sync highlight (`"Synced N offline action(s) from Driver Arjun Gowda — ORD-2026-014..."`), also logged in **Dashboard → Bot Hub**.

---

### Step 5: Driver Reports `SOC 22` via WhatsApp (Baileys) & Telegram `/alerts`
1. From Arjun's whitelisted WhatsApp (`+919845000201`), reply to the paired gateway:
   ```text
   SOC 22
   ```
   *(You can also showcase WhatsApp's numbered menu by sending `2` first, then replying `22` — normalized across both `@s.whatsapp.net` and `@lid` JIDs.)*
2. **Show judges**:
   - Gateway updates `KA-01-EV-1001` via FastAPI (`X-Idempotency-Key` + `X-Bot-User-Id`), triggers a **`Low SoC warning`** alert, and immediately replies on WhatsApp comparing **Off-Peak AC Hub (`OFF_PEAK_AC`) vs. Partial DC Top-Up**.
   - In **Telegram**, send `/alerts` (or observe the proactive push arriving within 3s) showing the new **Low SoC warning** alert from `/backend`, then run `/fleet` or `/report`.

---

### Step 6: Live What-If Disruption — Disable Charger Station
1. Back on the Dashboard **What-If Disruption Simulator** bar:
   - Click **Koramangala Depot AC Hub** chip to toggle **Disable Station** ON.
   - Click **Run Optimizer**.
2. **Show judges**:
   - All scheduled charging sessions instantly re-route away from Depot AC to remaining active fast-charge stations (`Whitefield Express DC Plaza` / `Peenya Industrial Fast-Charge`), before/after KPIs update live, the Recharts Charging Gantt & Power Curve redraw immediately, and an audit `INFO` alert logs the simulated outage.

---

## Automated Verification Commands

```powershell
# 1. Full Phase 9 End-to-End Smoke Test (repo root)
.\backend\.venv\Scripts\python.exe -m pytest .\tests\test_e2e_flow.py -v

# 2. Full Backend Suite (Schema, Optimizer, Ed25519 QR, Offline Sync, Bot Bridge)
Push-Location backend; .\.venv\Scripts\python.exe -m pytest -v; Pop-Location

# 3. Dashboard TypeScript + Vite Production Build
Push-Location dashboard; npm run build; Pop-Location

# 4. Telegram Bot Suite (python-telegram-bot v22.8 polling & commands)
Push-Location telegram-bot; .\.venv\Scripts\python.exe -m pytest -v; Pop-Location

# 5. WhatsApp Gateway Suite (Baileys v7.2.4 pinned, node:sqlite, LID & anti-ban)
Push-Location whatsapp-bot; npm test; Pop-Location
```
