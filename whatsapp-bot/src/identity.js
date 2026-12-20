import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import {
  isJidBroadcast,
  isJidGroup,
  isJidNewsletter,
  isJidStatusBroadcast,
  isLidUser,
  isHostedLidUser,
  isPnUser,
  isHostedPnUser,
  jidNormalizedUser,
} from "baileys";
import { normalizeDigits } from "./config.js";

export function isForbiddenBroadcastOrGroup(jid) {
  if (!jid) return false;
  const s = String(jid).trim().toLowerCase();
  return Boolean(
    isJidGroup(s) ||
      isJidBroadcast(s) ||
      isJidStatusBroadcast(s) ||
      isJidNewsletter(s) ||
      s.endsWith("@g.us") ||
      s.endsWith("@broadcast") ||
      s.endsWith("@newsletter")
  );
}

export function normalizeJid(raw) {
  if (!raw) return null;
  const trimmed = String(raw).trim();
  if (!trimmed) return null;

  if (!trimmed.includes("@")) {
    if (/[,;\s]/.test(trimmed)) return null;
    const digits = normalizeDigits(trimmed);
    return digits.length >= 7 && digits.length <= 15 ? `${digits}@s.whatsapp.net` : null;
  }

  let normalized;
  try {
    normalized = jidNormalizedUser(trimmed);
  } catch {
    normalized = trimmed;
  }
  const [userPartRaw, domainRaw] = normalized.split("@");
  const baseUser = (userPartRaw || "").split(":")[0].trim();
  if (!baseUser || !domainRaw) return null;

  const dom = domainRaw.toLowerCase();
  if (dom === "c.us" || dom === "hosted" || dom === "s.whatsapp.net") {
    return `${baseUser}@s.whatsapp.net`;
  }
  if (dom === "lid" || dom === "hosted.lid") {
    return `${baseUser}@lid`;
  }
  return `${baseUser}@${dom}`;
}

export function isAnyLidJid(jid) {
  if (!jid) return false;
  const norm = normalizeJid(jid);
  return Boolean(norm && (norm.endsWith("@lid") || isLidUser(norm) || isHostedLidUser(norm)));
}

export function isAnyPnJid(jid) {
  if (!jid) return false;
  const norm = normalizeJid(jid);
  return Boolean(norm && (norm.endsWith("@s.whatsapp.net") || isPnUser(norm) || isHostedPnUser(norm)));
}

export class LidIdentityStore {
  /**
   * Persistent single-process SQLite store (`node:sqlite`) mapping WhatsApp @lid
   * identifiers to canonical @s.whatsapp.net phone JIDs.
   */
  constructor(dbPath) {
    this.dbPath = dbPath;
    if (dbPath !== ":memory:") {
      fs.mkdirSync(path.dirname(dbPath), { recursive: true });
    }
    this.db = new DatabaseSync(dbPath);
    this.db.exec("PRAGMA busy_timeout = 5000;");
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS lid_pn_map (
        lid_jid TEXT PRIMARY KEY,
        pn_jid TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );
      CREATE INDEX IF NOT EXISTS idx_lid_pn_map_pn ON lid_pn_map(pn_jid);
    `);
  }

  saveMapping(lidJid, pnJid) {
    const normLid = normalizeJid(lidJid);
    const normPn = normalizeJid(pnJid);
    if (!normLid || !normPn || !normLid.endsWith("@lid") || !normPn.endsWith("@s.whatsapp.net")) {
      return null;
    }
    const stmt = this.db.prepare(`
      INSERT INTO lid_pn_map (lid_jid, pn_jid, updated_at)
      VALUES (?, ?, ?)
      ON CONFLICT(lid_jid) DO UPDATE SET pn_jid = excluded.pn_jid, updated_at = excluded.updated_at
    `);
    stmt.run(normLid, normPn, new Date().toISOString());
    return { lidJid: normLid, pnJid: normPn };
  }

  getPNForLID(lidJid) {
    const normLid = normalizeJid(lidJid);
    if (!normLid) return null;
    const row = this.db.prepare("SELECT pn_jid FROM lid_pn_map WHERE lid_jid = ?").get(normLid);
    return row ? row.pn_jid : null;
  }

  getLIDForPN(pnJid) {
    const normPn = normalizeJid(pnJid);
    if (!normPn) return null;
    const row = this.db
      .prepare("SELECT lid_jid FROM lid_pn_map WHERE pn_jid = ? ORDER BY updated_at DESC LIMIT 1")
      .get(normPn);
    return row ? row.lid_jid : null;
  }

  close() {
    try {
      this.db.close();
    } catch {
      // already closed
    }
  }
}

export async function resolveIncomingSenderIdentity({
  msgKey,
  sock = null,
  lidStore = null,
  backendClient,
  logger = console,
}) {
  const rawRemote = normalizeJid(msgKey?.remoteJid);
  const rawRemoteAlt = normalizeJid(msgKey?.remoteJidAlt);
  const rawParticipant = normalizeJid(msgKey?.participant);
  const rawParticipantAlt = normalizeJid(msgKey?.participantAlt);

  if (!rawRemote || isForbiddenBroadcastOrGroup(rawRemote)) {
    return null;
  }

  // Extract both PN (@s.whatsapp.net) and LID (@lid) representations if present on the envelope
  const candidates = [rawRemote, rawRemoteAlt, rawParticipant, rawParticipantAlt].filter(Boolean);
  let pnJid = candidates.find((c) => isAnyPnJid(c)) || null;
  const lidJid = candidates.find((c) => isAnyLidJid(c)) || null;

  // Resolve missing PN JID from Baileys Signal LID mapping or local SQLite cache
  if (!pnJid && lidJid) {
    if (sock?.signalRepository?.lidMapping?.getPNForLID) {
      try {
        const mapped = await sock.signalRepository.lidMapping.getPNForLID(msgKey.remoteJid);
        if (mapped) {
          pnJid = normalizeJid(mapped);
        }
      } catch (err) {
        logger?.debug?.({ err }, "signalRepository.lidMapping.getPNForLID lookup failed");
      }
    }
    if (!pnJid && lidStore) {
      pnJid = lidStore.getPNForLID(lidJid);
    }
  }

  // Persist discovered LID <-> PN mapping in both local SQLite store and backend DB
  if (lidJid && pnJid) {
    lidStore?.saveMapping(lidJid, pnJid);
    try {
      await backendClient.bindWhatsAppLid({ lidJid, pnJid });
    } catch {
      // backend user might not exist if unknown stranger
    }
  }

  const phone = pnJid ? `+${normalizeDigits(pnJid.split("@")[0])}` : null;
  const user = await backendClient.resolveUser({
    whatsappJid: pnJid,
    whatsappLid: lidJid,
    phone,
  });

  if (!user) {
    return {
      user: null,
      replyJid: msgKey.remoteJid || pnJid || lidJid,
      canonicalJid: pnJid || lidJid,
      lidJid,
      pnJid,
      sessionKey: null,
    };
  }

  const canonicalJid = normalizeJid(user.canonical_whatsapp_jid || user.whatsapp_jid || pnJid) || pnJid;
  if (lidJid && canonicalJid && canonicalJid.endsWith("@s.whatsapp.net")) {
    lidStore?.saveMapping(lidJid, canonicalJid);
  }

  return {
    user,
    // Always reply directly on the transport JID WhatsApp expects, while sessionKey stays canonical!
    replyJid: msgKey.remoteJid || canonicalJid || lidJid,
    canonicalJid,
    lidJid,
    pnJid: canonicalJid,
    sessionKey: `user:${user.id}:${canonicalJid || user.id}`,
  };
}

export async function resolveOutboundTarget({
  target,
  sock = null,
  lidStore = null,
  backendClient = null,
  dispatchAlertJid = null,
}) {
  if (!target) return { sendJid: null, canonicalJid: null };
  const raw = String(target).trim();
  if (raw === "fleet-dispatch-wa" && dispatchAlertJid) {
    return { sendJid: dispatchAlertJid, canonicalJid: dispatchAlertJid };
  }
  if (isForbiddenBroadcastOrGroup(raw)) {
    return { sendJid: raw, canonicalJid: null };
  }

  const norm = normalizeJid(raw);
  if (!norm) {
    return { sendJid: raw, canonicalJid: null };
  }

  if (norm.endsWith("@s.whatsapp.net")) {
    return { sendJid: norm, canonicalJid: norm };
  }

  if (norm.endsWith("@lid")) {
    let pnJid = lidStore?.getPNForLID(norm) || null;
    if (!pnJid && sock?.signalRepository?.lidMapping?.getPNForLID) {
      try {
        const mapped = await sock.signalRepository.lidMapping.getPNForLID(norm);
        if (mapped) pnJid = normalizeJid(mapped);
      } catch {
        // ignore
      }
    }
    if (!pnJid && backendClient) {
      try {
        const user = await backendClient.resolveUser({ whatsappLid: norm });
        if (user?.canonical_whatsapp_jid) {
          pnJid = normalizeJid(user.canonical_whatsapp_jid);
        }
      } catch {
        // ignore
      }
    }
    return { sendJid: norm, canonicalJid: pnJid };
  }

  return { sendJid: norm, canonicalJid: norm };
}
