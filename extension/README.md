# EV FleetOS Chrome Extension (`/extension`)

Compact **Chrome Manifest V3** dispatcher popup for live EV fleet telemetry, optimization, and instant order capture.

## Permissions & Security
- `sidePanel`, `storage`, `activeTab`, `contextMenus`
- Opens as a crisp `420px` toolbar popup (`action.default_popup`) automatically connected as **Fleet Manager (`Meera Nair`)** with zero login prompt.
- Stores only the short-lived JWT, user summary, and configurable base URLs in `chrome.storage.local` — never passwords, API keys, or private keys.

## Load Unpacked in Google Chrome
1. Start `/backend` (`uvicorn app.main:app --host 127.0.0.1 --port 8000`) and `/dashboard` (`npm run dev`).
2. Open Chrome and navigate to `chrome://extensions/`.
3. Enable **Developer mode** (top-right toggle).
4. Click **Load unpacked** and select the `EVFleetOS/extension` directory (or click **Reload** if updating).
5. Click the **EV FleetOS** extension icon in your Chrome toolbar to open the floating popup.

## Live Demo Flow
- **Context Menu Capture**: Highlight any delivery row or email snippet (e.g., `ORD-901 | Koramangala Depot to Whitefield | 420 kg | 60 min | URGENT`) on any webpage, right-click → **Send to EV FleetOS**.
- **Instant Optimization & Dashboard Sync**: Click **Submit & Check EV Feasibility** (`source_channel="EXTENSION"`) to see instant assignment or infeasibility feedback, or inspect *Extension Imports* in the Web Command Center.
