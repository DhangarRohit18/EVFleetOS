import crypto from "node:crypto";
import http from "node:http";
import cors from "cors";
import express from "express";
import { WebSocket, WebSocketServer } from "ws";
import { GuardrailError } from "./rateLimiter.js";

export function timingSafeSecretMatch(candidate, expected) {
  if (!candidate || !expected) return false;
  const a = Buffer.from(String(candidate), "utf8");
  const b = Buffer.from(String(expected), "utf8");
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

export function extractSecretFromRequest(req) {
  const headerSecret = req.headers["x-bot-internal-secret"];
  if (typeof headerSecret === "string" && headerSecret.trim()) {
    return headerSecret.trim();
  }
  const authHeader = req.headers.authorization;
  if (typeof authHeader === "string" && authHeader.toLowerCase().startsWith("bearer ")) {
    return authHeader.slice(7).trim();
  }
  try {
    const parsedUrl = new URL(req.url || "/", "http://127.0.0.1");
    const qSecret = parsedUrl.searchParams.get("secret");
    if (qSecret) return qSecret.trim();
  } catch {
    // ignore malformed URL
  }
  return "";
}

export function createGatewayServer({ config, gateway }) {
  const app = express();
  app.use(express.json({ limit: "256kb" }));
  app.use(
    cors({
      origin: config.corsOrigins.length ? config.corsOrigins : false,
      credentials: false,
    })
  );

  const requireInternalSecret = (req, res, next) => {
    const supplied = extractSecretFromRequest(req);
    if (!timingSafeSecretMatch(supplied, config.botInternalSecret)) {
      return res.status(401).json({ detail: "Valid BOT_INTERNAL_SECRET required." });
    }
    return next();
  };

  app.get("/health", (_req, res) => {
    res.json({
      ok: true,
      service: "evfleetos-whatsapp-bot",
      baileys_version: "7.2.4",
      single_process: true,
    });
  });

  const handleStatus = (_req, res) => {
    res.json(gateway.getStatus());
  };

  app.get("/wa/status", requireInternalSecret, handleStatus);
  app.get("/status", requireInternalSecret, handleStatus);

  app.post("/wa/regenerate", requireInternalSecret, async (_req, res) => {
    try {
      await gateway.regenerateQr();
      for (let i = 0; i < 16; i += 1) {
        const st = gateway.getStatus();
        if (st.status === "QR_READY" && st.qrDataUrl) {
          return res.json(st);
        }
        await new Promise((r) => setTimeout(r, 400));
      }
      return res.json(gateway.getStatus());
    } catch (err) {
      return res.status(500).json({ detail: err?.message || "Failed to regenerate QR." });
    }
  });

  app.post("/wa/allow-contact", requireInternalSecret, (req, res) => {
    const body = req.body || {};
    const target = body.target || body.jid_or_phone || body.jid || body.phone;
    const canonical = body.canonical_jid || null;
    const added = gateway.allowContact(target, canonical);
    if (!added) {
      return res.status(400).json({ detail: "Invalid phone number or WhatsApp JID." });
    }
    return res.json({ ok: true, status: gateway.getStatus() });
  });

  app.post("/wa/send", requireInternalSecret, async (req, res) => {
    try {
      const body = req.body || {};
      const to = body.to || body.recipient || body.jid || body.phone;
      const message = body.message || body.text;
      const out = await gateway.sendText({
        to,
        message,
        notificationId: body.notification_id ?? null,
        alertId: body.alert_id ?? null,
        userId: body.user_id ?? null,
        bypassDedupe: Boolean(body.bypass_dedupe),
        fromBackendWebhook: Boolean(body.from_backend_webhook),
      });
      return res.json(out);
    } catch (err) {
      if (err instanceof GuardrailError) {
        return res.status(err.statusCode).json({
          detail: err.message,
          code: err.code,
        });
      }
      const status = err?.statusCode || 500;
      return res.status(status).json({
        detail: err?.message || "Failed to send WhatsApp message.",
        code: err?.code || "SEND_FAILED",
      });
    }
  });

  const server = http.createServer(app);
  const wss = new WebSocketServer({ noServer: true });

  const broadcastStatus = (payload) => {
    const serialized = JSON.stringify(payload);
    for (const client of wss.clients) {
      if (client.readyState === WebSocket.OPEN) {
        client.send(serialized);
      }
    }
  };
  gateway.on("status", broadcastStatus);

  server.on("upgrade", (req, socket, head) => {
    let pathname = "/";
    try {
      pathname = new URL(req.url || "/", "http://127.0.0.1").pathname;
    } catch {
      socket.destroy();
      return;
    }

    if (pathname !== "/wa/ws" && pathname !== "/ws") {
      socket.write("HTTP/1.1 404 Not Found\r\n\r\n");
      socket.destroy();
      return;
    }

    const supplied = extractSecretFromRequest(req);
    if (!timingSafeSecretMatch(supplied, config.botInternalSecret)) {
      socket.write("HTTP/1.1 401 Unauthorized\r\n\r\n");
      socket.destroy();
      return;
    }

    wss.handleUpgrade(req, socket, head, (ws) => {
      wss.emit("connection", ws, req);
    });
  });

  wss.on("connection", (ws) => {
    ws.send(JSON.stringify(gateway.getStatus()));
  });

  const closeAll = async () => {
    gateway.off("status", broadcastStatus);
    for (const client of wss.clients) {
      try {
        client.close();
      } catch {
        // ignore
      }
    }
    await new Promise((resolve) => wss.close(resolve));
    await new Promise((resolve) => server.close(resolve));
  };

  return { app, server, wss, closeAll };
}
