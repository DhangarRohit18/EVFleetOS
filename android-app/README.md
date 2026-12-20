# EV FleetOS Driver App (`/android-app`)

Native Kotlin + XML Android Studio project designed **offline-first** for EV fleet drivers.
No API keys, JWT secrets, bot tokens, or Ed25519 private keys are stored in the app — only the backend's **Ed25519 public key** is cached locally for offline QR verification.

---

## Architecture Highlights
- **Room SQLite (`AppDatabase`)**: Single source of truth (`cached_shift`, `cached_deliveries`, `cached_stations`, `outbox_events`, `local_proof_photos`).
- **Zero-Network Ed25519 QR Verification (`Ed25519QrVerifier`)**: CameraX + ML Kit scans Vehicle Handover (`VEH`) and Charger Bay (`BAY`) QRs offline and verifies signatures locally using BouncyCastle `Ed25519Signer`.
- **On-Device Safe-Range Guard (`BatteryRangeGuard`)**: Continuously estimates remaining SoC across pending stops and recommends the nearest cached charging station when projected SoC drops below `min_reserve_soc_pct` (15%).
- **WorkManager Auto-Sync (`OutboxSyncWorker`)**: Watches `NetworkType.CONNECTED` with exponential backoff and flushes `outbox_events` chronologically by `device_timestamp` to `POST /sync/events` using UUIDv4 `idempotency_key`s.
- **Emergency SMS Fallback**: When SoC `< 20%` or a delivery is `DELAYED`, opens `Intent.ACTION_SENDTO` pre-filled with `EVF|<vehicle_id>|SOC<pct>|<delivery_id>|<status>`.

---

## Live Hackathon Demo Walkthrough: Airplane Mode ON → OFF

1. **Preload Shift (Online)**:
   - Start `/backend` on port `8000` (seeded via `python -m app.db.init_db --reset --seed`).
   - Open the app on Android Emulator (`http://10.0.2.2:8000/`) or physical phone on LAN (`http://<HOST_IP>:8000/`).
   - Sign in as `arjun.driver@evfleetos.in` / `EvFleet@2026`.
   - Top banner shows **ONLINE · Synced** (green). Deliveries, vehicle specs, route polylines, stations, and the Ed25519 public key are now cached in Room.

2. **Toggle Airplane Mode ON**:
   - Top banner switches immediately to **OFFLINE · 0 events queued** (amber).

3. **Zero-Network QR Verification**:
   - Tap **Scan Vehicle / Bay QR** and scan the printed Vehicle QR (`EV-01`) from `/qr/printable-sheet` (or tap **Paste / Test Signed QR JSON (Emulator)**).
   - Verify offline succeeds (green banner: unlocks shift checklist & queues `QR_HANDOVER`).
   - Test tampering: alter a single character (e.g. `cap_kwh`) and scan — rejected immediately in red (`TAMPERED OR UNTRUSTED QR`).

4. **Offline Delivery Execution & Safe-Range Guard**:
   - Tap **Accept** → **Start Trip** → **Arrived** → **Complete Delivery** (with optional compressed JPEG proof photo) or **Report Delay**.
   - Tap **Manual SoC** and enter `17` -> Safe-Range Guard banner highlights projected SoC below 15% with nearest cached charger distance, and **Send Emergency SMS** appears pre-filled with `EVF|EV-01|SOC17|ORD-2026-014|LOWBAT`.
   - Banner now shows **OFFLINE · X events queued**. Tap **Outbox (X)** to inspect UUIDv4 `idempotency_key`s (`PENDING`).

5. **Toggle Airplane Mode OFF**:
   - `WorkManager` (`NetworkType.CONNECTED`) automatically triggers `OutboxSyncWorker` (or tap **Sync Now**).
   - Queued events upload chronologically to `POST /sync/events`.
   - Top banner returns to **ONLINE · Synced**, Outbox items flip to `SYNCED` (or `CONFLICT` if a manager reassigned the stop on the web dashboard while offline), and the Web Dashboard displays `DELAYED_OFFLINE_SYNC` audit entries + Telegram/WhatsApp notifications.
