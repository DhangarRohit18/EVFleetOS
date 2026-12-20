import { normalizeDigits } from "./config.js";
import { isForbiddenBroadcastOrGroup, normalizeJid } from "./identity.js";

export class GuardrailError extends Error {
  constructor(message, code, statusCode = 403) {
    super(message);
    this.name = "GuardrailError";
    this.code = code;
    this.statusCode = statusCode;
  }
}

export class OutboundRateLimiter {
  /**
   * Anti-ban outbound gate:
   * - Single recipient only (blocks arrays, groups, broadcasts, channels).
   * - Strictly enforces whitelisted phone/JID membership.
   * - Throttles bursts with minimum send spacing, per-minute sliding cap,
   *   per-recipient cooldown, and alert deduplication.
   */
  constructor({
    whitelistDigits,
    minSendIntervalMs = 1500,
    burstMaxPerMin = 20,
    perRecipientCooldownMs = 2500,
    alertDedupeWindowMs = 60000,
    maxQueueDepth = 30,
  }) {
    this.whitelistDigits = whitelistDigits;
    this.minSendIntervalMs = minSendIntervalMs;
    this.burstMaxPerMin = burstMaxPerMin;
    this.perRecipientCooldownMs = perRecipientCooldownMs;
    this.alertDedupeWindowMs = alertDedupeWindowMs;
    this.maxQueueDepth = maxQueueDepth;

    this.sentTimestamps = [];
    this.lastRecipientSendAt = new Map();
    this.recentMessageHashes = new Map();
    this.allowedLids = new Set();
    this.lastGlobalSendAt = 0;
    this.queueTail = Promise.resolve();
    this.queuedCount = 0;
  }

  allowTarget(targetJidOrPhone) {
    if (!targetJidOrPhone || isForbiddenBroadcastOrGroup(targetJidOrPhone)) return false;
    const raw = String(targetJidOrPhone).trim();
    const norm = normalizeJid(raw);
    if (norm && norm.endsWith("@lid")) {
      this.allowedLids.add(norm);
      return true;
    }
    const base = norm ? norm.split("@")[0] : raw.split("@")[0];
    const digits = normalizeDigits(base);
    if (digits.length >= 7 && digits.length <= 15) {
      this.whitelistDigits.add(digits);
      if (digits.length >= 10) this.whitelistDigits.add(digits.slice(-10));
      return true;
    }
    return false;
  }

  isWhitelistedTarget(targetJidOrPhone, resolvedCanonicalJid = null) {
    if (Array.isArray(targetJidOrPhone) || /[,;\s]/.test(String(targetJidOrPhone || "").trim())) {
      return false;
    }
    const candidates = [targetJidOrPhone, resolvedCanonicalJid].filter(Boolean);
    for (const raw of candidates) {
      if (isForbiddenBroadcastOrGroup(raw)) {
        return false;
      }
      const norm = normalizeJid(raw);
      if (!norm) continue;
      if (norm.endsWith("@lid")) {
        if (this.allowedLids.has(norm)) return true;
        continue;
      }
      const digits = normalizeDigits(norm.split("@")[0]);
      if (
        digits.length >= 10 &&
        digits.length <= 15 &&
        (this.whitelistDigits.has(digits) || this.whitelistDigits.has(digits.slice(-10)))
      ) {
        return true;
      }
    }
    return false;
  }

  _pruneWindow(now) {
    const cutoff = now - 60_000;
    while (this.sentTimestamps.length > 0 && this.sentTimestamps[0] < cutoff) {
      this.sentTimestamps.shift();
    }
    for (const [k, ts] of this.recentMessageHashes.entries()) {
      if (now - ts > this.alertDedupeWindowMs) {
        this.recentMessageHashes.delete(k);
      }
    }
  }

  async scheduleSend(targetJid, canonicalJid, message, sendFn, options = {}) {
    if (Array.isArray(targetJid) || /[,;\s]/.test(String(targetJid || "").trim())) {
      throw new GuardrailError(
        "Bulk or multi-recipient broadcasts are blocked by anti-ban policy.",
        "BULK_BLOCKED",
        403
      );
    }
    if (isForbiddenBroadcastOrGroup(targetJid)) {
      throw new GuardrailError(
        "Group, status broadcast, and channel JIDs are blocked by anti-ban policy.",
        "GROUP_OR_BROADCAST_BLOCKED",
        403
      );
    }
    if (!this.isWhitelistedTarget(targetJid, canonicalJid)) {
      throw new GuardrailError(
        `Recipient '${targetJid}' is not in WA_WHITELIST_PHONES.`,
        "NOT_WHITELISTED",
        403
      );
    }

    const dedupeKey = `${canonicalJid || targetJid}::${String(message).trim()}`;
    const nowPre = Date.now();
    this._pruneWindow(nowPre);
    if (!options.bypassDedupe && this.recentMessageHashes.has(dedupeKey)) {
      throw new GuardrailError(
        "Duplicate alert suppressed inside anti-ban dedupe window.",
        "DUPLICATE_SUPPRESSED",
        429
      );
    }

    if (this.queuedCount >= this.maxQueueDepth) {
      throw new GuardrailError(
        "Outbound WhatsApp queue full; burst throttled to protect session.",
        "QUEUE_FULL",
        429
      );
    }

    this.queuedCount += 1;
    const job = this.queueTail.then(async () => {
      try {
        const now = Date.now();
        this._pruneWindow(now);

        if (this.sentTimestamps.length >= this.burstMaxPerMin) {
          throw new GuardrailError(
            `Burst limit reached (${this.burstMaxPerMin} messages/minute).`,
            "RATE_LIMIT_MINUTE_CAP",
            429
          );
        }

        const recipientKey = canonicalJid || normalizeJid(targetJid) || targetJid;
        const lastRecipAt = this.lastRecipientSendAt.get(recipientKey) || 0;
        const recipientWait = Math.max(0, lastRecipAt + this.perRecipientCooldownMs - now);
        const globalWait = Math.max(0, this.lastGlobalSendAt + this.minSendIntervalMs - now);
        const waitMs = Math.max(recipientWait, globalWait);
        if (waitMs > 0) {
          await new Promise((resolve) => setTimeout(resolve, waitMs));
        }

        const sendAt = Date.now();
        this._pruneWindow(sendAt);
        if (this.sentTimestamps.length >= this.burstMaxPerMin) {
          throw new GuardrailError(
            `Burst limit reached (${this.burstMaxPerMin} messages/minute).`,
            "RATE_LIMIT_MINUTE_CAP",
            429
          );
        }

        const res = await sendFn();
        const doneAt = Date.now();
        this.lastGlobalSendAt = doneAt;
        this.lastRecipientSendAt.set(recipientKey, doneAt);
        this.sentTimestamps.push(doneAt);
        this.recentMessageHashes.set(dedupeKey, doneAt);
        return res;
      } finally {
        this.queuedCount -= 1;
      }
    });

    this.queueTail = job.catch(() => {});
    return job;
  }
}
