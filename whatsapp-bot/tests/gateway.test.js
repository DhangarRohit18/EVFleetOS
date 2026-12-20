import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import pino from "pino";
import QRCode from "qrcode";
import { useSqliteAuthState } from "baileys";
import { WebSocket } from "ws";
import { BackendClient } from "../src/backendClient.js";
import { WhatsAppGateway } from "../src/baileysGateway.js";
import { loadConfig } from "../src/config.js";
import { createGatewayServer } from "../src/server.js";

const TEST_SECRET = "test-internal-secret-value-12345";
const TEST_BOT_KEY = "test-bot-service-key-value-12345";
const UUID_V4_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function makeMockBackend() {
  const calls = [];
  const lidMap = new Map();
  const vehicles = [
    {
      id: 1,
      reg_number: "KA-01-EV-1001",
      model: "Tata Ace EV",
      current_soc_pct: 88.0,
      status: "ON_TRIP",
      sync_state: "LIVE",
      assigned_driver_id: 3,
    },
  ];
  const deliveries = [
    {
      id: 104,
      order_code: "DEL-104",
      pickup_address: "Koramangala Depot",
      drop_address: "Indiranagar 100ft Rd",
      distance_km: 8.4,
      payload_kg: 180,
      priority: "URGENT",
      status: "ASSIGNED",
      assigned_driver_id: 3,
    },
  ];
  const users = [
    {
      id: 1,
      name: "Meera Nair",
      email: "manager@evfleetos.in",
      role: "MANAGER",
      phone: "+919845000101",
      whatsapp_jid: "919845000101@s.whatsapp.net",
      canonical_whatsapp_jid: "919845000101@s.whatsapp.net",
    },
    {
      id: 3,
      name: "Arjun Gowda",
      email: "arjun.driver@evfleetos.in",
      role: "DRIVER",
      phone: "+919845000201",
      whatsapp_jid: "919845000201@s.whatsapp.net",
      canonical_whatsapp_jid: "919845000201@s.whatsapp.net",
    },
  ];
  const notificationsLogged = [];
  const acked = [];

  const mockFetch = async (rawUrl, init = {}) => {
    const url = new URL(rawUrl);
    const method = (init.method || "GET").toUpperCase();
    const headers = new Headers(init.headers || {});
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ method, path: url.pathname, search: url.search, headers: Object.fromEntries(headers), body });

    assert.equal(headers.get("x-bot-api-key"), TEST_BOT_KEY);

    const jsonRes = (obj, status = 200, extraHeaders = {}) =>
      new Response(JSON.stringify(obj), {
        status,
        headers: { "Content-Type": "application/json", ...extraHeaders },
      });

    if (url.pathname === "/bot/whatsapp/bind-lid" && method === "POST") {
      const pnUser = users.find((u) => u.canonical_whatsapp_jid === body.pn_jid) || users[1];
      lidMap.set(body.lid_jid, pnUser);
      return jsonRes({
        user_id: pnUser.id,
        name: pnUser.name,
        lid_jid: body.lid_jid,
        canonical_jid: pnUser.canonical_whatsapp_jid,
      });
    }

    if (url.pathname === "/bot/users/resolve" && method === "GET") {
      const jid = url.searchParams.get("whatsapp_jid");
      const lid = url.searchParams.get("whatsapp_lid");
      const phone = url.searchParams.get("phone");
      if (lid && lidMap.has(lid)) {
        return jsonRes(lidMap.get(lid));
      }
      if (jid && jid.endsWith("@lid") && lidMap.has(jid)) {
        return jsonRes(lidMap.get(jid));
      }
      const matched = users.find(
        (u) =>
          (jid && u.whatsapp_jid === jid) ||
          (phone && u.phone.replace(/\D/g, "").endsWith(phone.replace(/\D/g, "").slice(-10)))
      );
      if (!matched) return jsonRes({ detail: "User not matched." }, 404);
      return jsonRes(matched);
    }

    if (url.pathname === "/vehicles" && method === "GET") {
      const drvId = url.searchParams.get("assigned_driver_id");
      const list = drvId ? vehicles.filter((v) => String(v.assigned_driver_id) === drvId) : vehicles;
      return jsonRes(list);
    }

    if (url.pathname.startsWith("/vehicles/") && method === "PATCH") {
      const vid = Number(url.pathname.split("/").pop());
      const veh = vehicles.find((v) => v.id === vid);
      if (!veh) return jsonRes({ detail: "Not found" }, 404);
      veh.current_soc_pct = Number(body.current_soc_pct);
      return jsonRes(veh, 200, { "X-Idempotency-Status": "APPLIED" });
    }

    if (url.pathname === "/deliveries" && method === "GET") {
      const drvId = url.searchParams.get("assigned_driver_id");
      const list = drvId ? deliveries.filter((d) => String(d.assigned_driver_id) === drvId) : deliveries;
      return jsonRes(list);
    }

    if (url.pathname.startsWith("/deliveries/") && method === "PATCH") {
      const did = Number(url.pathname.split("/").pop());
      const del = deliveries.find((d) => d.id === did);
      if (!del) return jsonRes({ detail: "Not found" }, 404);
      del.status = body.status;
      return jsonRes(del, 200, { "X-Idempotency-Status": "APPLIED" });
    }

    if (url.pathname === "/bot/charger-request" && method === "POST") {
      return jsonRes(
        {
          sync_status: "APPLIED",
          vehicle_reg: "KA-01-EV-1001",
          station_name: "Koramangala Depot AC Hub",
          port_no: 2,
          message:
            "Recommended charger for KA-01-EV-1001 (SoC 28%): Koramangala Depot AC Hub Bay #2 (AC 22.0 kW, OFF_PEAK INR 5.50/kWh, ~0.4 km away).",
        },
        200,
        { "X-Idempotency-Status": "APPLIED" }
      );
    }

    if (url.pathname === "/dashboard/summary" && method === "GET") {
      return jsonRes({
        fleet_counts: {
          total_vehicles: 10,
          available: 4,
          on_trip: 3,
          charging: 2,
          maintenance: 1,
          offline_cached: 1,
        },
        delivery_counts: { pending: 5, assigned: 3, in_progress: 2, completed: 4, delayed: 1 },
        latest_optimization: {
          id: 9,
          delta: { energy_saved_kwh: 14.2, cost_saved_inr: 312.5, peak_kw_reduced: 28.0 },
        },
        offline_cached_vehicles: [{ id: 5, reg_number: "KA-01-EV-1005", driver_name: "Vikram Hegde" }],
        active_alerts: [{ severity: "CRITICAL", message: "Low battery alert: KA-01-EV-1004 at 18% SoC." }],
      });
    }

    if (url.pathname === "/optimize" && method === "POST") {
      return jsonRes(
        {
          optimization_run: {
            id: 9,
            delta: { energy_saved_kwh: 15.1, cost_saved_inr: 340.0, peak_kw_reduced: 30.0 },
          },
          assignments: [{ id: 1 }, { id: 2 }],
          unserved_deliveries: [],
          charging_sessions: [{ id: 7 }],
        },
        200,
        { "X-Idempotency-Status": "APPLIED" }
      );
    }

    if (url.pathname === "/bot/notifications/log" && method === "POST") {
      notificationsLogged.push(body);
      return jsonRes({ id: notificationsLogged.length, delivery_status: "SENT" });
    }

    if (url.pathname.startsWith("/bot/notifications/") && url.pathname.endsWith("/ack")) {
      acked.push(body);
      return jsonRes({ id: 1, delivery_status: body.delivery_status });
    }

    if (url.pathname === "/bot/notifications/pending") {
      return jsonRes([]);
    }

    if (url.pathname === "/bot/users/demo-driver" && method === "GET") {
      return jsonRes({
        id: 3,
        name: "Arjun Gowda",
        role: "DRIVER",
        phone: "+919845000201",
        whatsapp_jid: "919845000201@s.whatsapp.net",
        canonical_whatsapp_jid: "919845000201@s.whatsapp.net",
        is_demo_guest: true,
      });
    }

    return jsonRes({ detail: `Unhandled mock route ${method} ${url.pathname}` }, 404);
  };

  return { mockFetch, calls, vehicles, deliveries, notificationsLogged, acked };
}

test("Baileys pinned strictly at 7.2.4, zero useMultiFileAuthState, and real node:sqlite persistence", async () => {
  const pkg = JSON.parse(
    fs.readFileSync(path.resolve("node_modules/baileys/package.json"), "utf8")
  );
  assert.equal(pkg.name, "baileys");
  assert.equal(pkg.version, "7.2.4");

  const srcFiles = fs.readdirSync(path.resolve("src")).filter((f) => f.endsWith(".js"));
  for (const f of srcFiles) {
    const content = fs.readFileSync(path.join("src", f), "utf8");
    assert.equal(content.includes("useMultiFileAuthState"), false, `Forbidden useMultiFileAuthState found in ${f}`);
  }

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "evfleet-baileys-sqlite-"));
  const dbPath = path.join(tmpDir, "auth.sqlite");
  try {
    const first = await useSqliteAuthState({ dbPath, driver: "node:sqlite" });
    assert.ok(first.state.creds.registrationId);
    first.state.creds.me = { id: "919845000101@s.whatsapp.net", name: "EV FleetOS Bot" };
    await first.saveCreds();
    first.close();

    const reopened = await useSqliteAuthState({ dbPath, driver: "node:sqlite" });
    assert.equal(reopened.state.creds.me?.id, "919845000101@s.whatsapp.net");
    reopened.close();
  } finally {
    try {
      fs.rmSync(tmpDir, { recursive: true, force: true, maxRetries: 6, retryDelay: 50 });
    } catch {
      // Windows SQLite handle release can lag slightly after test close
    }
  }
});

test("Secured /wa/status, WS QR_READY/CONNECTED stream, /wa/send, anti-ban guardrails, LID normalization, and menu commands", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "evfleet-wa-gw-"));
  const mock = makeMockBackend();
  const config = loadConfig({
    host: "127.0.0.1",
    port: 0,
    botInternalSecret: TEST_SECRET,
    botServiceApiKey: TEST_BOT_KEY,
    sqliteDbPath: path.join(tmpDir, "auth.sqlite"),
    lidMapDbPath: path.join(tmpDir, "lid.sqlite"),
    lockFilePath: path.join(tmpDir, "gateway.pid"),
    whitelistPhones: "+919845000101,+919845000201",
    dispatchAlertPhone: "+919845000101",
    minSendIntervalMs: 5,
    burstMaxPerMin: 8,
    perRecipientCooldownMs: 5,
    alertDedupeWindowMs: 60000,
    pollPendingIntervalMs: 0,
    selfTestAllowed: false,
    allowDemoGuestDm: false,
    replyOnlyMode: false,
  });

  const backendClient = new BackendClient({
    baseUrl: config.backendBaseUrl,
    botApiKey: config.botServiceApiKey,
    fetchImpl: mock.mockFetch,
  });
  const gateway = new WhatsAppGateway({
    config,
    backendClient,
    logger: pino({ level: "silent" }),
  });

  const sentPackets = [];
  gateway.sock = {
    sendMessage: async (jid, content) => {
      sentPackets.push({ jid, text: content.text });
      return { key: { id: `msg-${sentPackets.length}` } };
    },
    signalRepository: {
      lidMapping: {
        getPNForLID: async (lid) => (lid.startsWith("24819204810291") ? "919845000201@s.whatsapp.net" : null),
      },
    },
  };

  const { server, closeAll } = createGatewayServer({ config, gateway });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const addr = server.address();
  const baseHttp = `http://127.0.0.1:${addr.port}`;
  const baseWs = `ws://127.0.0.1:${addr.port}`;

  try {
    // 1. Unauthenticated /wa/status and /wa/send must fail with 401
    assert.equal((await fetch(`${baseHttp}/wa/status`)).status, 401);
    assert.equal(
      (
        await fetch(`${baseHttp}/wa/send`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ to: "+919845000201", message: "test" }),
        })
      ).status,
      401
    );

    // Unauthorized WS connection rejected
    await assert.rejects(
      new Promise((resolve, reject) => {
        const badWs = new WebSocket(`${baseWs}/wa/ws`);
        badWs.on("open", () => resolve("unexpected"));
        badWs.on("error", reject);
      })
    );

    // 2. Authorized WS receives initial DISCONNECTED -> QR_READY -> CONNECTED states
    const wsFrames = [];
    const ws = new WebSocket(`${baseWs}/wa/ws`, {
      headers: { "X-Bot-Internal-Secret": TEST_SECRET },
    });
    ws.on("message", (buf) => {
      wsFrames.push(JSON.parse(buf.toString()));
    });
    await new Promise((resolve, reject) => {
      ws.once("open", resolve);
      ws.once("error", reject);
    });
    await new Promise((r) => setTimeout(r, 40));

    const sampleQr = "2@EVFLEETOS_TEST_QR";
    const qrDataUrl = await QRCode.toDataURL(sampleQr);
    gateway._setStatus({ status: "QR_READY", qr: sampleQr, qrDataUrl });
    await new Promise((r) => setTimeout(r, 40));

    const qrRes = await fetch(`${baseHttp}/wa/status`, {
      headers: { "X-Bot-Internal-Secret": TEST_SECRET },
    });
    assert.equal(qrRes.status, 200);
    const qrJson = await qrRes.json();
    assert.equal(qrJson.status, "QR_READY");
    assert.ok(qrJson.qrDataUrl.startsWith("data:image/png;base64,"));

    gateway._setStatus({
      status: "CONNECTED",
      qr: null,
      qrDataUrl: null,
      jid: "919845000101@s.whatsapp.net",
      phone: "+919845000101",
    });
    await new Promise((r) => setTimeout(r, 40));
    ws.close();

    assert.deepEqual(
      wsFrames.map((f) => f.status),
      ["DISCONNECTED", "QR_READY", "CONNECTED"]
    );

    // 3. Anti-ban guardrails: block non-whitelisted, group, and bulk targets
    const nonWl = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({ to: "+919999999999", message: "hello" }),
    });
    assert.equal(nonWl.status, 403);

    const grp = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({ to: "120363000000000@g.us", message: "spam" }),
    });
    assert.equal(grp.status, 403);

    const bulk = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({ to: "+919845000201,+919845000101", message: "bulk" }),
    });
    assert.equal(bulk.status, 403);

    // Valid whitelisted outbound send + duplicate alert dedupe suppression
    const okSend = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({
        recipient: "919845000201@s.whatsapp.net",
        message: "Assigned DEL-104 on KA-01-EV-1001",
        user_id: 3,
      }),
    });
    assert.equal(okSend.status, 200);
    assert.equal(mock.notificationsLogged.length, 1);

    // FastAPI webhook fleet-wide alert routes safely to whitelisted WA_DISPATCH_ALERT_PHONE without duplicate re-log
    const webhookDispatch = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({
        recipient: "fleet-dispatch-wa",
        message: "Low battery alert: KA-01-EV-1004 dropped to 17.5% SoC.",
        from_backend_webhook: true,
      }),
    });
    assert.equal(webhookDispatch.status, 200);
    assert.equal((await webhookDispatch.json()).recipient, "919845000101@s.whatsapp.net");
    assert.equal(mock.notificationsLogged.length, 1);

    const dupAlert = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({
        recipient: "919845000201@s.whatsapp.net",
        message: "Assigned DEL-104 on KA-01-EV-1001",
      }),
    });
    assert.equal(dupAlert.status, 429);

    // 4. Unified @s.whatsapp.net + @lid session across multi-step menu ("2" -> "18")
    await gateway.processIncomingMessage({
      key: { remoteJid: "919845000201:4@s.whatsapp.net", fromMe: false, id: "in-1" },
      message: { conversation: "2" },
    });
    assert.match(sentPackets.at(-1).text, /Reply with your current battery SoC/);

    // Next reply comes from Arjun's @lid JID -> resolves via lidMapping + shares same canonical prompt
    await gateway.processIncomingMessage({
      key: {
        remoteJid: "24819204810291:0@lid",
        remoteJidAlt: "919845000201@s.whatsapp.net",
        fromMe: false,
        id: "in-2",
      },
      message: { extendedTextMessage: { text: "22" } },
    });
    assert.equal(mock.vehicles[0].current_soc_pct, 22);
    assert.match(sentPackets.at(-1).text, /Updated KA-01-EV-1001 SoC to 22\.0%/);
    assert.match(sentPackets.at(-1).text, /Koramangala Depot AC Hub Bay #2/);

    // 5. Short commands: CHARGE, DONE DEL-104, and Manager OPTIMIZE + FLEET — all pass UUIDv4 idempotency_key
    await gateway.processIncomingMessage({
      key: { remoteJid: "24819204810291@lid", fromMe: false, id: "in-3" },
      message: { conversation: "CHARGE" },
    });
    assert.match(sentPackets.at(-1).text, /Koramangala Depot AC Hub Bay #2/);

    await gateway.processIncomingMessage({
      key: { remoteJid: "919845000201@s.whatsapp.net", fromMe: false, id: "in-4" },
      message: { conversation: "DONE DEL-104" },
    });
    assert.equal(mock.deliveries[0].status, "COMPLETED");
    assert.match(sentPackets.at(-1).text, /DEL-104 marked COMPLETED/);

    await gateway.processIncomingMessage({
      key: { remoteJid: "919845000101@s.whatsapp.net", fromMe: false, id: "in-5" },
      message: { conversation: "3" },
    });
    assert.match(sentPackets.at(-1).text, /Optimization Run #9/);
    assert.match(sentPackets.at(-1).text, /INR 340/);

    await gateway.processIncomingMessage({
      key: { remoteJid: "919845000101@s.whatsapp.net", fromMe: false, id: "in-6" },
      message: { conversation: "FLEET" },
    });
    assert.match(sentPackets.at(-1).text, /3 active \| 2 charging/);
    assert.match(sentPackets.at(-1).text, /INR 312\.5/);

    // Verify all mutating backend calls carried UUIDv4 X-Idempotency-Key
    const mutations = mock.calls.filter((c) => ["PATCH", "POST"].includes(c.method) && !c.path.startsWith("/bot/notifications") && c.path !== "/bot/whatsapp/bind-lid");
    assert.ok(mutations.length >= 4);
    for (const m of mutations) {
      assert.match(m.headers["x-idempotency-key"] || "", UUID_V4_RE);
    }

    // Burst rate cap test (max 5/min reached after earlier sends)
    const burstResp = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({
        recipient: "919845000101@s.whatsapp.net",
        message: "Extra burst check",
      }),
    });
    assert.equal(burstResp.status, 429);

    // 6. Verify /wa/allow-contact approves new target and self-chat deduplicates sent messages
    const allowRes = await fetch(`${baseHttp}/wa/allow-contact`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({ target: "+919975819201" }),
    });
    assert.equal(allowRes.status, 200);
    assert.equal(gateway.rateLimiter.isWhitelistedTarget("919975819201@s.whatsapp.net"), true);

    gateway.config.selfTestAllowed = true;
    gateway.ownPnJid = "919845000101@s.whatsapp.net";
    gateway.sentBotMessageIds.add("bot-loop-id-1");
    const loopSkip = await gateway.processIncomingMessage({
      key: { remoteJid: "919845000101@s.whatsapp.net", fromMe: true, id: "bot-loop-id-1" },
      message: { conversation: "HELP" },
    });
    assert.equal(loopSkip, null);

    // Clear intentional burst-cap exhaustion from earlier assertion before testing #7/#8
    gateway.rateLimiter.sentTimestamps = [];
    gateway.rateLimiter.lastRecipientSendAt.clear();
    gateway.rateLimiter.lastGlobalSendAt = 0;

    // 7. deviceSentMessage unwrapping + Manager self-chat SOC command
    const selfSocReply = await gateway.processIncomingMessage({
      key: { remoteJid: "919845000101@s.whatsapp.net", fromMe: true, id: "self-dev-1" },
      message: { deviceSentMessage: { destinationJid: "919845000101@s.whatsapp.net", message: { conversation: "SOC 24" } } },
    });
    assert.match(selfSocReply || "", /Updated KA-01-EV-1001 SoC to 24\.0%/);

    // 8. Demo Guest DM fallback replies to external 1-on-1 @lid sender when WA_ALLOW_DEMO_GUEST_DM=true
    gateway.config.allowDemoGuestDm = true;
    const guestReply = await gateway.processIncomingMessage({
      key: { remoteJid: "999888777666@lid", fromMe: false, id: "guest-dm-1" },
      pushName: "Jury Tester",
      message: { conversation: "Hey, quick question" },
    });
    assert.match(guestReply || "", /EV FleetOS Driver Menu/);

    // Subsequent casual banter from non-fleet guest is ignored (no "Unrecognized command" spam), while real commands work
    const banterSkip = await gateway.processIncomingMessage({
      key: { remoteJid: "999888777666@lid", fromMe: false, id: "guest-dm-2" },
      pushName: "Jury Tester",
      message: { conversation: "ok thanks call you later" },
    });
    assert.equal(banterSkip, null);

    // 9. Reply-only mode blocks unsolicited outbound pushes while still replying to incoming 1-on-1 DMs (never groups)
    gateway.config.replyOnlyMode = true;
    const unsolicitedRes = await fetch(`${baseHttp}/wa/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Bot-Internal-Secret": TEST_SECRET },
      body: JSON.stringify({ recipient: "919699080943@s.whatsapp.net", message: "Unsolicited push" }),
    });
    assert.equal(unsolicitedRes.status, 403);
    assert.equal((await unsolicitedRes.json()).code, "REPLY_ONLY_MODE");

    const grpMsg = await gateway.processIncomingMessage({
      key: { remoteJid: "120363999999999@g.us", participant: "919699080943@s.whatsapp.net", fromMe: false, id: "grp-1" },
      message: { conversation: "HELP" },
    });
    assert.equal(grpMsg, null);

    const allowedDmReply = await gateway.processIncomingMessage({
      key: { remoteJid: "919699080943@s.whatsapp.net", fromMe: false, id: "drv-dm-1" },
      message: { conversation: "HELP" },
    });
    assert.match(allowedDmReply || "", /EV FleetOS Driver Menu/);
  } finally {
    await gateway.stop();
    await closeAll();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
