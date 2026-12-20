import EventEmitter from "node:events";
import fs from "node:fs";
import path from "node:path";
import pino from "pino";
import QRCode from "qrcode";
import {
  Browsers,
  DisconnectReason,
  fetchLatestBaileysVersion,
  makeCacheableSignalKeyStore,
  makeWASocket,
  useSqliteAuthState,
} from "baileys";
import { CommandProcessor, extractMessageText } from "./commandParser.js";
import { normalizeDigits } from "./config.js";
import {
  isForbiddenBroadcastOrGroup,
  LidIdentityStore,
  normalizeJid,
  resolveIncomingSenderIdentity,
  resolveOutboundTarget,
} from "./identity.js";
import { GuardrailError, OutboundRateLimiter } from "./rateLimiter.js";

export const BAILEYS_PINNED_VERSION = "7.2.4";

export class WhatsAppGateway extends EventEmitter {
  /**
   * Single-process WhatsApp gateway wrapping official Baileys v7.2.4 + useSqliteAuthState (node:sqlite).
   */
  constructor({ config, backendClient, logger = pino({ level: "info" }) }) {
    super();
    this.config = config;
    this.backendClient = backendClient;
    this.logger = logger;
    this.lidStore = new LidIdentityStore(config.lidMapDbPath);
    this.commandProcessor = new CommandProcessor({ backendClient });
    this.rateLimiter = new OutboundRateLimiter({
      whitelistDigits: config.whitelistDigits,
      minSendIntervalMs: config.minSendIntervalMs,
      burstMaxPerMin: config.burstMaxPerMin,
      perRecipientCooldownMs: config.perRecipientCooldownMs,
      alertDedupeWindowMs: config.alertDedupeWindowMs,
    });

    this.authHandle = null;
    this.sock = null;
    this.stopping = false;
    this.reconnectTimer = null;
    this.pollTimer = null;
    this.ownPnJid = null;
    this.ownLidJid = null;
    this.ownerRegistered = false;
    this.startedAtSec = Math.floor(Date.now() / 1000);
    this.sentBotMessageIds = new Set();
    this.processedInboundIds = new Set();
    this.repliedInitialDms = new Set();
    this.recentUnregisteredSenders = [];

    this.statePayload = {
      status: "DISCONNECTED",
      qr: null,
      qrDataUrl: null,
      jid: null,
      phone: null,
      recentUnregisteredSenders: [],
      message: "Gateway initialized",
      baileys_version: BAILEYS_PINNED_VERSION,
      sqlite_auth: "node:sqlite",
      single_process: true,
      updated_at: new Date().toISOString(),
    };
  }

  getStatus() {
    return {
      ...this.statePayload,
      recentUnregisteredSenders: [...this.recentUnregisteredSenders],
    };
  }

  allowContact(targetOrPhone, canonicalJid = null) {
    const ok1 = this.rateLimiter.allowTarget(targetOrPhone);
    const ok2 = canonicalJid ? this.rateLimiter.allowTarget(canonicalJid) : false;
    const normT = normalizeJid(targetOrPhone);
    const normC = normalizeJid(canonicalJid);
    if (normT && normC && normT.endsWith("@lid") && normC.endsWith("@s.whatsapp.net")) {
      this.lidStore.saveMapping(normT, normC);
    }
    if (ok1 || ok2) {
      this.recentUnregisteredSenders = this.recentUnregisteredSenders.filter(
        (item) => normalizeJid(item.jid) !== normT
      );
      this._setStatus({});
      return true;
    }
    return false;
  }

  _setStatus(patch) {
    this.statePayload = {
      ...this.statePayload,
      ...patch,
      updated_at: new Date().toISOString(),
    };
    this.emit("status", this.getStatus());
  }

  async startSocket() {
    if (this.stopping) return;
    if (this.config.sqliteDbPath !== ":memory:") {
      fs.mkdirSync(path.dirname(this.config.sqliteDbPath), { recursive: true });
    }

    if (!this.authHandle) {
      this.authHandle = await useSqliteAuthState({
        dbPath: this.config.sqliteDbPath,
        driver: "node:sqlite",
      });
    }

    let waVersion;
    try {
      const verRes = await fetchLatestBaileysVersion();
      waVersion = verRes?.version;
    } catch (err) {
      this.logger.warn({ err }, "Could not fetch latest WhatsApp Web version; using Baileys default");
    }

    const { state, saveCreds } = this.authHandle;
    const sock = makeWASocket({
      ...(waVersion ? { version: waVersion } : {}),
      auth: {
        creds: state.creds,
        keys: makeCacheableSignalKeyStore(state.keys, this.logger),
      },
      logger: this.logger.child({ module: "baileys" }),
      browser: Browsers.ubuntu("EVFleetOS"),
      markOnlineOnConnect: false,
      syncFullHistory: false,
    });
    this.sock = sock;

    sock.ev.on("creds.update", async () => {
      try {
        await saveCreds();
      } catch (err) {
        this.logger.error({ err }, "Failed saving Baileys SQLite auth creds");
      }
    });

    sock.ev.on("lid-mapping.update", async (mapping) => {
      if (mapping?.lid && mapping?.pn) {
        this.lidStore.saveMapping(mapping.lid, mapping.pn);
        try {
          await this.backendClient.bindWhatsAppLid({
            lidJid: mapping.lid,
            pnJid: mapping.pn,
          });
        } catch {
          // ignore if contact is not a fleet user
        }
      }
    });

    sock.ev.on("messaging-history.set", async ({ lidPnMappings }) => {
      if (Array.isArray(lidPnMappings)) {
        for (const pair of lidPnMappings) {
          if (pair?.lid && pair?.pn) {
            this.lidStore.saveMapping(pair.lid, pair.pn);
          }
        }
      }
    });

    sock.ev.on("connection.update", async (update) => {
      const { connection, lastDisconnect, qr } = update;
      if (qr) {
        let qrDataUrl = null;
        try {
          qrDataUrl = await QRCode.toDataURL(qr, { width: 280, margin: 2 });
        } catch (err) {
          this.logger.warn({ err }, "QR PNG encoding failed");
        }
        this._setStatus({
          status: "QR_READY",
          qr,
          qrDataUrl,
          jid: null,
          phone: null,
          message: "Scan QR code in WhatsApp -> Linked Devices",
        });
      }

      if (connection === "open") {
        const jid = normalizeJid(sock.user?.id || state.creds?.me?.id) || null;
        const lid = normalizeJid(sock.user?.lid || state.creds?.me?.lid) || null;
        const phone = jid ? `+${normalizeDigits(jid.split("@")[0])}` : null;
        this.ownPnJid = jid;
        this.ownLidJid = lid;
        this.ownerRegistered = false;
        if (jid) this.rateLimiter.allowTarget(jid);
        if (lid) this.rateLimiter.allowTarget(lid);
        if (jid && lid) this.lidStore.saveMapping(lid, jid);
        this.backendClient
          .registerOwner({ pnJid: jid, lidJid: lid })
          .then(() => {
            this.ownerRegistered = true;
          })
          .catch((err) => {
            this.logger.warn({ err }, "Could not auto-register linked owner as manager on backend (will retry)");
          });
        this._setStatus({
          status: "CONNECTED",
          qr: null,
          qrDataUrl: null,
          jid,
          phone,
          message: "WhatsApp Baileys session linked via node:sqlite",
        });
        this._startPendingPoll();
      } else if (connection === "close") {
        this._stopPendingPoll();
        const code = lastDisconnect?.error?.output?.statusCode;
        if (code === DisconnectReason.connectionReplaced) {
          this._setStatus({
            status: "DISCONNECTED",
            qr: null,
            qrDataUrl: null,
            message: "Connection replaced by another WhatsApp session; stopped to prevent multi-process ban.",
          });
          return;
        }
        if (code === DisconnectReason.loggedOut) {
          await this._resetAuthState();
          this._setStatus({
            status: "DISCONNECTED",
            qr: null,
            qrDataUrl: null,
            jid: null,
            phone: null,
            message: "WhatsApp session logged out; generating fresh QR to re-link...",
          });
          if (!this.stopping) {
            this._scheduleReconnect(1500);
          }
          return;
        }
        this._setStatus({
          status: "DISCONNECTED",
          qr: null,
          qrDataUrl: null,
          message: `Connection closed (code ${code ?? "unknown"}); reconnecting cleanly...`,
        });
        if (!this.stopping) {
          this._scheduleReconnect(3000);
        }
      }
    });

    sock.ev.on("messages.upsert", async ({ messages, type }) => {
      const nowSec = Math.floor(Date.now() / 1000);
      for (const msg of messages || []) {
        const tsNum = Number(msg?.messageTimestamp || 0);
        if (tsNum > 0 && tsNum < this.startedAtSec - 15) {
          continue;
        }
        const isRecentLive =
          type === "notify" || (type === "append" && tsNum >= this.startedAtSec - 15 && nowSec - tsNum <= 60);
        if (!isRecentLive) {
          continue;
        }
        await this.processIncomingMessage(msg);
      }
    });
  }

  _scheduleReconnect(delayMs) {
    if (this.reconnectTimer || this.stopping) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.startSocket().catch((err) => {
        this.logger.error({ err }, "WhatsApp socket reconnect failed");
      });
    }, delayMs);
  }

  async processIncomingMessage(msg) {
    try {
      if (!msg?.key?.remoteJid) return null;
      if (msg.key.id) {
        if (this.sentBotMessageIds.has(msg.key.id)) return null;
        if (this.processedInboundIds.has(msg.key.id)) return null;
        this.processedInboundIds.add(msg.key.id);
        if (this.processedInboundIds.size > 500) {
          const oldest = this.processedInboundIds.values().next().value;
          this.processedInboundIds.delete(oldest);
        }
      }
      if (
        isForbiddenBroadcastOrGroup(msg.key.remoteJid) ||
        isForbiddenBroadcastOrGroup(msg.key.remoteJidAlt) ||
        isForbiddenBroadcastOrGroup(msg.key.participant)
      ) {
        return null;
      }

      if (!this.ownLidJid && (this.sock?.user?.lid || this.authHandle?.state?.creds?.me?.lid)) {
        this.ownLidJid = normalizeJid(this.sock?.user?.lid || this.authHandle?.state?.creds?.me?.lid);
      }

      const normRemote = normalizeJid(msg.key.remoteJid);
      const normRemoteAlt = normalizeJid(msg.key.remoteJidAlt);
      if (msg.key.fromMe) {
        if (!this.config.selfTestAllowed) return null;
        const isSelfChat =
          (this.ownPnJid === null && this.ownLidJid === null) ||
          normRemote === this.ownPnJid ||
          normRemote === this.ownLidJid ||
          (normRemoteAlt !== null && (normRemoteAlt === this.ownPnJid || normRemoteAlt === this.ownLidJid));
        if (!isSelfChat) return null;
      }

      const text = extractMessageText(msg.message);
      if (!text.trim()) return null;

      this.logger.info(
        {
          fromMe: Boolean(msg.key.fromMe),
          remoteJid: msg.key.remoteJid,
          remoteJidAlt: msg.key.remoteJidAlt || null,
          textPreview: text.trim().slice(0, 60),
        },
        "Processing incoming WhatsApp command"
      );

      if (
        msg.key.fromMe &&
        /^(EV FleetOS|Optimization Run #|Active Alerts \(|Fleet Vehicles:|Charging Sessions:|Updated KA-|Delivery (?:ORD|DEL)-|Recommended \(|Active\/scheduled slot|Unrecognized (?:manager )?command:)/i.test(
          text.trim()
        )
      ) {
        return null;
      }

      let identity = await resolveIncomingSenderIdentity({
        msgKey: msg.key,
        sock: this.sock,
        lidStore: this.lidStore,
        backendClient: this.backendClient,
        logger: this.logger,
      });

      if (!identity?.user) {
        const senderEntry = {
          jid: normRemote || msg.key.remoteJid,
          lidJid: identity?.lidJid || null,
          pnJid: identity?.pnJid || null,
          pushName: msg.pushName || "Unknown",
          text: text.slice(0, 100),
          receivedAt: new Date().toISOString(),
        };
        this.recentUnregisteredSenders = [
          senderEntry,
          ...this.recentUnregisteredSenders.filter((s) => s.jid !== senderEntry.jid),
        ].slice(0, 12);
        this._setStatus({});

        if (!msg.key.fromMe && this.config.allowDemoGuestDm && typeof this.backendClient.resolveDemoDriver === "function") {
          const demoDriver = await this.backendClient.resolveDemoDriver().catch(() => null);
          if (demoDriver) {
            const replyTarget = msg.key.remoteJid || identity?.replyJid;
            if (replyTarget) {
              this.rateLimiter.allowTarget(replyTarget);
              identity = {
                user: demoDriver,
                replyJid: replyTarget,
                canonicalJid: normalizeJid(demoDriver.canonical_whatsapp_jid || replyTarget),
                lidJid: identity?.lidJid || null,
                pnJid: identity?.pnJid || null,
                sessionKey: `guest:${replyTarget}`,
                isGuestFallback: true,
              };
            }
          }
        }

        if (!identity?.user) {
          this.logger.info(
            { remoteJid: msg.key.remoteJid },
            "Ignoring WhatsApp message from unregistered sender"
          );
          return null;
        }
      }

      if (identity.canonicalJid) this.rateLimiter.allowTarget(identity.canonicalJid);
      if (!this.rateLimiter.isWhitelistedTarget(identity.replyJid, identity.canonicalJid)) {
        this.logger.warn(
          { userId: identity.user.id, canonicalJid: identity.canonicalJid },
          "Blocked reply to non-whitelisted WhatsApp contact"
        );
        return null;
      }

      const trimmedCmd = text.trim();
      const upperCmd = trimmedCmd.toUpperCase();
      const looksLikeCommand =
        /^(?:HELP|MENU|HI|HELLO|HEY|START|CANCEL|[0-5]|SOC|BATTERY|DONE|DELIVERED|COMPLETE|ACCEPT|DELAY|CHARGE|CHARGER|BAY|FLEET|SUMMARY|ALERTS|OPTIMIZE|OPT|VEHICLES|CHARGING)\b/i.test(
          upperCmd
        ) || Boolean(this.commandProcessor._getPrompt(identity.sessionKey));

      let effectiveText = trimmedCmd;
      const senderBucketKey = normalizeJid(identity.replyJid) || identity.sessionKey;
      if (identity.isGuestFallback) {
        if (!this.repliedInitialDms.has(senderBucketKey)) {
          this.repliedInitialDms.add(senderBucketKey);
          if (!looksLikeCommand) {
            effectiveText = "HELP";
          }
        } else if (!looksLikeCommand) {
          this.logger.info(
            { remoteJid: msg.key.remoteJid },
            "Skipping non-command follow-up after initial DM reply"
          );
          return null;
        }
      } else if (!looksLikeCommand && !this.repliedInitialDms.has(senderBucketKey)) {
        this.repliedInitialDms.add(senderBucketKey);
        effectiveText = "HELP";
      }

      const replyText = await this.commandProcessor.handleText({
        user: identity.user,
        sessionKey: identity.sessionKey,
        rawText: effectiveText,
      });

      if (replyText) {
        await this.sendText({
          to: identity.replyJid,
          canonicalJid: identity.canonicalJid,
          message: replyText,
          userId: identity.user.id,
          bypassDedupe: true,
          isReply: true,
        });
      }
      return replyText;
    } catch (err) {
      this.logger.error({ err }, "Failed handling incoming WhatsApp message");
      return null;
    }
  }

  async sendText({
    to,
    canonicalJid = null,
    message,
    notificationId = null,
    alertId = null,
    userId = null,
    bypassDedupe = false,
    fromBackendWebhook = false,
    isReply = false,
  }) {
    if (!to || !message) {
      throw new GuardrailError("Both recipient and non-empty message are required.", "INVALID_PAYLOAD", 400);
    }
    if (this.config.replyOnlyMode && !isReply) {
      throw new GuardrailError(
        "Reply-only mode active: bot only replies to incoming 1-on-1 user messages.",
        "REPLY_ONLY_MODE",
        403
      );
    }
    if (Array.isArray(to) || /[,;\s]/.test(String(to).trim())) {
      throw new GuardrailError(
        "Bulk or multi-recipient broadcasts are blocked by anti-ban policy.",
        "BULK_BLOCKED",
        403
      );
    }

    const resolved = await resolveOutboundTarget({
      target: to,
      sock: this.sock,
      lidStore: this.lidStore,
      backendClient: this.backendClient,
      dispatchAlertJid: this.config.dispatchAlertJid,
    });
    const effectiveCanonical = canonicalJid || resolved.canonicalJid;
    const sendJid = resolved.sendJid || to;

    if (!this.sock || this.statePayload.status !== "CONNECTED") {
      // Still enforce whitelist/guardrail even when disconnected
      if (!this.rateLimiter.isWhitelistedTarget(sendJid, effectiveCanonical)) {
        throw new GuardrailError(
          `Recipient '${to}' is not in WA_WHITELIST_PHONES.`,
          "NOT_WHITELISTED",
          403
        );
      }
      if (notificationId) {
        await this.backendClient
          .ackNotification(notificationId, { deliveryStatus: "PENDING" })
          .catch(() => {});
      }
      const err = new Error("WhatsApp socket is not connected yet.");
      err.statusCode = 503;
      err.code = "NOT_CONNECTED";
      throw err;
    }

    const result = await this.rateLimiter.scheduleSend(
      sendJid,
      effectiveCanonical,
      message,
      async () => {
        const res = await this.sock.sendMessage(sendJid, { text: message });
        if (res?.key?.id) {
          this.sentBotMessageIds.add(res.key.id);
          if (this.sentBotMessageIds.size > 300) {
            const first = this.sentBotMessageIds.values().next().value;
            this.sentBotMessageIds.delete(first);
          }
        }
        return res;
      },
      { bypassDedupe }
    );

    const logRecipient = effectiveCanonical || sendJid;
    if (notificationId) {
      await this.backendClient
        .ackNotification(notificationId, {
          deliveryStatus: "SENT",
          recipient: logRecipient,
        })
        .catch(() => {});
    } else if (!fromBackendWebhook) {
      await this.backendClient
        .logNotification({
          recipient: logRecipient,
          message,
          deliveryStatus: "SENT",
          userId,
          alertId,
        })
        .catch(() => {});
    }

    return {
      ok: true,
      recipient: logRecipient,
      transport_jid: sendJid,
      message_id: result?.key?.id || null,
    };
  }

  _startPendingPoll() {
    if (this.config.replyOnlyMode || this.pollTimer || this.config.pollPendingIntervalMs <= 0) return;
    this.pollTimer = setInterval(() => {
      this.drainPendingNotifications().catch((err) => {
        this.logger.warn({ err }, "Pending WhatsApp poll tick failed");
      });
    }, this.config.pollPendingIntervalMs);
  }

  _stopPendingPoll() {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  async drainPendingNotifications() {
    if (this.config.replyOnlyMode || this.statePayload.status !== "CONNECTED") return 0;
    if (!this.ownerRegistered && this.ownPnJid && typeof this.backendClient.registerOwner === "function") {
      try {
        await this.backendClient.registerOwner({ pnJid: this.ownPnJid, lidJid: this.ownLidJid });
        this.ownerRegistered = true;
      } catch {
        // retry on next tick
      }
    }
    const items = await this.backendClient.getPendingNotifications(10);
    let sent = 0;
    for (const item of items || []) {
      try {
        await this.sendText({
          to: item.recipient,
          message: item.message,
          notificationId: item.id,
          alertId: item.alert_id,
          userId: item.user_id,
        });
        sent += 1;
      } catch (err) {
        if (err instanceof GuardrailError && err.code === "NOT_WHITELISTED") {
          await this.backendClient
            .ackNotification(item.id, { deliveryStatus: "FAILED" })
            .catch(() => {});
        }
      }
    }
    return sent;
  }

  async _resetAuthState() {
    this.ownPnJid = null;
    this.ownLidJid = null;
    this.ownerRegistered = false;
    if (this.authHandle?.close) {
      try {
        this.authHandle.close();
      } catch {
        // ignore
      }
    }
    this.authHandle = null;
    if (this.config.sqliteDbPath && this.config.sqliteDbPath !== ":memory:") {
      for (const suffix of ["", "-wal", "-shm"]) {
        const target = `${this.config.sqliteDbPath}${suffix}`;
        try {
          if (fs.existsSync(target)) {
            fs.rmSync(target, { force: true, maxRetries: 5, retryDelay: 50 });
          }
        } catch {
          // ignore if handle still closing
        }
      }
    }
  }

  async regenerateQr() {
    this._stopPendingPoll();
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.sock) {
      try {
        this.sock.end(undefined);
      } catch {
        // ignore
      }
      this.sock = null;
    }
    await this._resetAuthState();
    this._setStatus({
      status: "CONNECTING",
      qr: null,
      qrDataUrl: null,
      jid: null,
      phone: null,
      message: "Regenerating fresh WhatsApp login QR...",
    });
    await this.startSocket();
    return this.getStatus();
  }

  async stop() {
    this.stopping = true;
    this._stopPendingPoll();
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.sock) {
      try {
        this.sock.end(undefined);
      } catch {
        // ignore
      }
      this.sock = null;
    }
    if (this.authHandle?.close) {
      try {
        this.authHandle.close();
      } catch {
        // ignore
      }
      this.authHandle = null;
    }
    this.lidStore.close();
    this._setStatus({ status: "DISCONNECTED", qr: null, qrDataUrl: null, message: "Gateway stopped" });
  }
}
