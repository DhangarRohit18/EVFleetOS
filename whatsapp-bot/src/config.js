import dotenv from "dotenv";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT_DIR = path.resolve(__dirname, "..");

dotenv.config({ path: path.join(ROOT_DIR, ".env") });

export function normalizeDigits(raw) {
  return String(raw || "").replace(/\D+/g, "");
}

export function parseWhitelist(rawCsv) {
  const digitsSet = new Set();
  const jidSet = new Set();
  for (const part of String(rawCsv || "").split(",")) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const digits = normalizeDigits(trimmed.split("@")[0]);
    if (digits.length >= 7) {
      digitsSet.add(digits);
      digitsSet.add(digits.slice(-10));
      jidSet.add(`${digits}@s.whatsapp.net`);
    }
  }
  return { digitsSet, jidSet };
}

export function loadConfig(overrides = {}) {
  const rawWhitelist = overrides.whitelistPhones ?? process.env.WA_WHITELIST_PHONES ?? "";
  const { digitsSet, jidSet } = parseWhitelist(rawWhitelist);

  const sqliteDbPath =
    overrides.sqliteDbPath ??
    (process.env.WA_SQLITE_DB_PATH
      ? path.resolve(ROOT_DIR, process.env.WA_SQLITE_DB_PATH)
      : path.join(ROOT_DIR, "data", "baileys-auth.sqlite"));

  const corsRaw = overrides.corsOrigins ?? process.env.CORS_ORIGINS ?? "http://localhost:5173";

  const rawDispatchPhone = overrides.dispatchAlertPhone ?? process.env.WA_DISPATCH_ALERT_PHONE ?? "";
  const dispatchDigits = normalizeDigits(rawDispatchPhone);
  const dispatchAlertJid =
    dispatchDigits.length >= 10 && dispatchDigits.length <= 15 && digitsSet.has(dispatchDigits)
      ? `${dispatchDigits}@s.whatsapp.net`
      : null;

  const cfg = {
    rootDir: ROOT_DIR,
    host: overrides.host ?? process.env.HOST ?? "127.0.0.1",
    port: Number(overrides.port ?? process.env.PORT ?? 3100),
    backendBaseUrl: (overrides.backendBaseUrl ?? process.env.BACKEND_BASE_URL ?? "http://127.0.0.1:8000").replace(
      /\/+$/,
      ""
    ),
    botServiceApiKey: String(overrides.botServiceApiKey ?? process.env.BOT_SERVICE_API_KEY ?? "").trim(),
    botInternalSecret: String(overrides.botInternalSecret ?? process.env.BOT_INTERNAL_SECRET ?? "").trim(),
    sqliteDbPath,
    lidMapDbPath:
      overrides.lidMapDbPath ??
      (sqliteDbPath === ":memory:" ? ":memory:" : path.join(path.dirname(sqliteDbPath), "lid-map.sqlite")),
    lockFilePath:
      overrides.lockFilePath ?? path.join(ROOT_DIR, "data", "gateway.pid"),
    whitelistDigits: digitsSet,
    whitelistJids: jidSet,
    dispatchAlertJid,
    minSendIntervalMs: Number(overrides.minSendIntervalMs ?? process.env.WA_MIN_SEND_INTERVAL_MS ?? 1500),
    burstMaxPerMin: Number(overrides.burstMaxPerMin ?? process.env.WA_BURST_MAX_PER_MIN ?? 20),
    perRecipientCooldownMs: Number(
      overrides.perRecipientCooldownMs ?? process.env.WA_PER_RECIPIENT_COOLDOWN_MS ?? 2500
    ),
    alertDedupeWindowMs: Number(
      overrides.alertDedupeWindowMs ?? process.env.WA_ALERT_DEDUPE_WINDOW_MS ?? 60000
    ),
    pollPendingIntervalMs: Number(
      overrides.pollPendingIntervalMs ?? process.env.WA_POLL_PENDING_INTERVAL_MS ?? 5000
    ),
    selfTestAllowed:
      String(overrides.selfTestAllowed ?? process.env.WA_SELF_TEST_ALLOWED ?? "false").toLowerCase() === "true",
    allowDemoGuestDm:
      String(overrides.allowDemoGuestDm ?? process.env.WA_ALLOW_DEMO_GUEST_DM ?? "false").toLowerCase() === "true",
    replyOnlyMode:
      String(overrides.replyOnlyMode ?? process.env.WA_REPLY_ONLY_MODE ?? "false").toLowerCase() === "true",
    corsOrigins: corsRaw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  };

  if (!cfg.botInternalSecret) {
    throw new Error("BOT_INTERNAL_SECRET must be set in whatsapp-bot/.env");
  }
  if (!cfg.botServiceApiKey) {
    throw new Error("BOT_SERVICE_API_KEY must be set in whatsapp-bot/.env");
  }
  return cfg;
}
