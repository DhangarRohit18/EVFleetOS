import crypto from "node:crypto";

const ACTIVE_DELIVERY_STATUSES = new Set(["ASSIGNED", "ACCEPTED", "IN_PROGRESS", "DELAYED"]);

export function extractMessageText(messageObj) {
  if (!messageObj || typeof messageObj !== "object") return "";
  if (messageObj.conversation) return String(messageObj.conversation);
  if (messageObj.extendedTextMessage?.text) return String(messageObj.extendedTextMessage.text);
  if (messageObj.imageMessage?.caption) return String(messageObj.imageMessage.caption);
  if (messageObj.videoMessage?.caption) return String(messageObj.videoMessage.caption);
  if (messageObj.documentWithCaptionMessage?.message) {
    return extractMessageText(messageObj.documentWithCaptionMessage.message);
  }
  if (messageObj.deviceSentMessage?.message) {
    return extractMessageText(messageObj.deviceSentMessage.message);
  }
  if (messageObj.associatedChildMessage?.message) {
    return extractMessageText(messageObj.associatedChildMessage.message);
  }
  if (messageObj.editedMessage?.message) {
    return extractMessageText(messageObj.editedMessage.message);
  }
  if (messageObj.protocolMessage?.editedMessage) {
    return extractMessageText(messageObj.protocolMessage.editedMessage);
  }
  if (messageObj.ephemeralMessage?.message) {
    return extractMessageText(messageObj.ephemeralMessage.message);
  }
  if (messageObj.viewOnceMessage?.message) {
    return extractMessageText(messageObj.viewOnceMessage.message);
  }
  if (messageObj.viewOnceMessageV2?.message) {
    return extractMessageText(messageObj.viewOnceMessageV2.message);
  }
  return "";
}

export function buildDriverMenu(user, vehicle = null) {
  const vehLabel = vehicle ? `${vehicle.reg_number} (${vehicle.current_soc_pct.toFixed(0)}% SoC)` : "No vehicle assigned";
  return [
    `EV FleetOS Driver Menu (${user.name})`,
    `Vehicle: ${vehLabel}`,
    "1. My Assignment",
    "2. Report SoC (or `SOC 28`)",
    "3. Mark Delivered (or `DONE DEL-104`)",
    "4. Request Charger (`CHARGE`)",
    "5. Report Delay (`DELAY DEL-104`)",
    "Reply with 1-5 or a short command (`HELP`).",
  ].join("\n");
}

export function buildManagerMenu(user) {
  return [
    `EV FleetOS Control Menu (${user.name} · ${user.role})`,
    "1. Fleet Summary (`FLEET`)",
    "2. Active Alerts (`ALERTS`)",
    "3. Run Optimizer (`OPTIMIZE`)",
    "4. Vehicles & Offline (`VEHICLES`)",
    "5. Charging Schedule (`CHARGING`)",
    "Reply with 1-5 or a command (`HELP`).",
  ].join("\n");
}

export class CommandProcessor {
  constructor({ backendClient }) {
    this.backendClient = backendClient;
    // Keyed strictly by canonical identity (`user:<id>:<pn_jid>`), never raw @lid or device JID
    this.pendingPrompts = new Map();
  }

  _clearPrompt(sessionKey) {
    if (sessionKey) this.pendingPrompts.delete(sessionKey);
  }

  _setPrompt(sessionKey, state) {
    if (sessionKey) {
      this.pendingPrompts.set(sessionKey, {
        ...state,
        expiresAt: Date.now() + 5 * 60_000,
      });
    }
  }

  _getPrompt(sessionKey) {
    if (!sessionKey) return null;
    const item = this.pendingPrompts.get(sessionKey);
    if (!item) return null;
    if (Date.now() > item.expiresAt) {
      this.pendingPrompts.delete(sessionKey);
      return null;
    }
    return item;
  }

  async handleText({ user, sessionKey, rawText, idempotencyKey = null }) {
    const text = String(rawText || "").trim();
    if (!text) {
      return this._renderHelp(user);
    }

    const upper = text.toUpperCase();
    const isManager = user.role === "MANAGER" || user.role === "ADMIN" || user.role === "OPERATOR";

    if (/^(HELP|MENU|HI|HELLO|START|0)$/i.test(upper)) {
      this._clearPrompt(sessionKey);
      return this._renderHelp(user);
    }

    if (/^CANCEL$/i.test(upper)) {
      this._clearPrompt(sessionKey);
      return "Cleared pending prompt. Reply `HELP` for the menu.";
    }

    // Check conversational prompt continuation (e.g. driver pressed "2" then replied "28")
    const pending = this._getPrompt(sessionKey);
    if (pending && !/^(HELP|MENU|SOC|DONE|DELIVERED|CHARGE|CHARGER|DELAY|FLEET|ALERTS|OPTIMIZE)/i.test(upper)) {
      if (pending.type === "AWAIT_SOC") {
        const numMatch = text.match(/(\d{1,3}(?:\.\d+)?)/);
        if (numMatch && !isManager) {
          this._clearPrompt(sessionKey);
          return this._handleReportSoc(user, Number(numMatch[1]), idempotencyKey);
        }
      } else if (pending.type === "AWAIT_DONE_ORDER" && !isManager) {
        const choiceMatch = text.match(/^(\d+)$/);
        if (choiceMatch && pending.orders) {
          const idx = Number(choiceMatch[1]) - 1;
          if (pending.orders[idx]) {
            this._clearPrompt(sessionKey);
            return this._handleDeliveryStatus(
              user,
              pending.orders[idx].order_code,
              "COMPLETED",
              idempotencyKey
            );
          }
        }
        if (/^(DEL[-\w]+)$/i.test(text.trim())) {
          this._clearPrompt(sessionKey);
          return this._handleDeliveryStatus(user, text.trim().toUpperCase(), "COMPLETED", idempotencyKey);
        }
      } else if (pending.type === "AWAIT_DELAY_ORDER" && !isManager) {
        this._clearPrompt(sessionKey);
        const token = text.trim().split(/\s+/)[0];
        const maybeOrder = /^DEL[-_A-Z0-9]+$/i.test(token) ? token.toUpperCase() : null;
        return this._handleDeliveryStatus(user, maybeOrder, "DELAYED", idempotencyKey);
      }
    }

    if (isManager) {
      return this._handleManagerCommand(user, text, upper, sessionKey, idempotencyKey);
    }
    return this._handleDriverCommand(user, text, upper, sessionKey, idempotencyKey);
  }

  async _renderHelp(user) {
    if (user.role === "MANAGER" || user.role === "ADMIN" || user.role === "OPERATOR") {
      return buildManagerMenu(user);
    }
    const vehicles = await this.backendClient.getVehicles({ assigned_driver_id: user.id });
    return buildDriverMenu(user, vehicles[0] || null);
  }

  async _handleDriverCommand(user, text, upper, sessionKey, idempotencyKey) {
    // Direct short commands
    const socMatch = upper.match(/^(?:SOC|BATTERY|2)\s+(\d{1,3}(?:\.\d+)?)\s*%?$/);
    if (socMatch) {
      this._clearPrompt(sessionKey);
      return this._handleReportSoc(user, Number(socMatch[1]), idempotencyKey);
    }

    const doneMatch = upper.match(/^(?:DONE|DELIVERED|COMPLETE|3)\s+(DEL[-_A-Z0-9]+)$/);
    if (doneMatch) {
      this._clearPrompt(sessionKey);
      return this._handleDeliveryStatus(user, doneMatch[1], "COMPLETED", idempotencyKey);
    }

    const startMatch = upper.match(/^(?:START|BEGIN)\s+(DEL[-_A-Z0-9]+)$/);
    if (startMatch) {
      this._clearPrompt(sessionKey);
      return this._handleDeliveryStatus(user, startMatch[1], "IN_PROGRESS", idempotencyKey);
    }

    const acceptMatch = upper.match(/^(?:ACCEPT)\s+(DEL[-_A-Z0-9]+)$/);
    if (acceptMatch) {
      this._clearPrompt(sessionKey);
      return this._handleDeliveryStatus(user, acceptMatch[1], "ACCEPTED", idempotencyKey);
    }

    const delayMatch = upper.match(/^(?:DELAY|5)(?:\s+(DEL[-_A-Z0-9]+))?(?:\s+.*)?$/);
    if (delayMatch) {
      this._clearPrompt(sessionKey);
      return this._handleDeliveryStatus(user, delayMatch[1] || null, "DELAYED", idempotencyKey);
    }

    if (/^(?:4|CHARGE|CHARGER|BAY)$/.test(upper)) {
      this._clearPrompt(sessionKey);
      return this._handleRequestCharger(user, idempotencyKey);
    }

    // Numbered menu choices 1..3
    if (/^(?:1|ASSIGNMENT|MY|STATUS)$/.test(upper)) {
      this._clearPrompt(sessionKey);
      return this._handleMyAssignment(user);
    }

    if (upper === "2" || upper === "SOC" || upper === "BATTERY") {
      this._setPrompt(sessionKey, { type: "AWAIT_SOC" });
      return "Reply with your current battery SoC % (0-100), e.g. `28` or `SOC 28`.";
    }

    if (upper === "3" || upper === "DONE" || upper === "DELIVERED") {
      const orders = await this._getActiveDriverDeliveries(user.id);
      if (orders.length === 0) {
        return "You have no active assigned deliveries to complete right now.";
      }
      if (orders.length === 1) {
        return this._handleDeliveryStatus(user, orders[0].order_code, "COMPLETED", idempotencyKey);
      }
      this._setPrompt(sessionKey, { type: "AWAIT_DONE_ORDER", orders });
      const lines = orders.map((o, idx) => `${idx + 1}. ${o.order_code} -> ${o.drop_address}`);
      return [
        "Which delivery is completed?",
        ...lines,
        "Reply with the number (`1`) or order code (`DONE DEL-104`).",
      ].join("\n");
    }

    return [
      `Unrecognized command: "${text}".`,
      await this._renderHelp(user),
    ].join("\n\n");
  }

  async _handleManagerCommand(user, text, upper, sessionKey, idempotencyKey) {
    this._clearPrompt(sessionKey);
    if (upper === "1" || upper === "FLEET" || upper === "SUMMARY") {
      const [s, vehicles] = await Promise.all([
        this.backendClient.getDashboardSummary(),
        this.backendClient.getVehicles(),
      ]);
      const fc = s.fleet_counts || {};
      const dc = s.delivery_counts || {};
      const optDelta = s.latest_optimization?.delta || {};
      const offCount = (s.offline_cached_vehicles || []).length || (fc.offline_cached ?? 0);
      const lowSocCount = (vehicles || []).filter((v) => Number(v.current_soc_pct) < 30).length;
      return [
        "EV FleetOS Live Summary:",
        `Vehicles: ${fc.total_vehicles ?? 0} total | ${fc.on_trip ?? 0} active | ${fc.charging ?? 0} charging | ${fc.available ?? 0} available | ${lowSocCount} low-SoC`,
        `Offline drivers: ${offCount} | Pending deliveries: ${dc.pending ?? 0} | Delayed: ${dc.delayed ?? 0}`,
        `Latest optimization savings (estimated): ${optDelta.energy_saved_kwh ?? 0} kWh | INR ${optDelta.cost_saved_inr ?? 0} | -${optDelta.peak_kw_reduced ?? 0} kW peak`,
      ].join("\n");
    }

    if (upper === "2" || upper === "ALERTS") {
      const s = await this.backendClient.getDashboardSummary();
      const alerts = s.active_alerts || [];
      if (alerts.length === 0) return "No unresolved active fleet alerts.";
      const lines = alerts.slice(0, 6).map((a) => `- [${a.severity}] ${a.message}`);
      return [`Active Alerts (${alerts.length}):`, ...lines].join("\n");
    }

    if (upper === "3" || upper === "OPTIMIZE" || upper === "OPT") {
      const { data, idempotencyStatus } = await this.backendClient.runOptimize({
        actorUserId: user.id,
        idempotencyKey: idempotencyKey || crypto.randomUUID(),
      });
      const d = data.optimization_run?.delta || {};
      const suffix = idempotencyStatus === "DUPLICATE_IGNORED" ? " [DUPLICATE_IGNORED]" : "";
      return [
        `Optimization Run #${data.optimization_run?.id ?? "?"}${suffix}`,
        `Assigned: ${data.assignments?.length ?? 0} | Unserved: ${data.unserved_deliveries?.length ?? 0} | Charging slots: ${data.charging_sessions?.length ?? 0}`,
        `Est. delta vs baseline: ${d.energy_saved_kwh ?? 0} kWh saved | INR ${d.cost_saved_inr ?? 0} | -${d.peak_kw_reduced ?? 0} kW peak`,
      ].join("\n");
    }

    if (upper === "4" || upper === "VEHICLES") {
      const vehicles = await this.backendClient.getVehicles();
      const lines = vehicles.slice(0, 10).map((v) => {
        const offTag = v.sync_state === "OFFLINE_CACHED" ? " [OFFLINE]" : "";
        return `- ${v.reg_number}: ${Number(v.current_soc_pct).toFixed(0)}% SoC | ${v.status}${offTag}`;
      });
      return ["Fleet Vehicles:", ...lines].join("\n");
    }

    if (upper === "5" || upper === "CHARGING") {
      const sessions = await this.backendClient.getChargingSessions();
      if (!sessions.length) return "No active or scheduled charging sessions.";
      const lines = sessions
        .slice(0, 8)
        .map(
          (cs) =>
            `- ${cs.reg_number} @ ${cs.station_name} Bay #${cs.port_no}: ${cs.start_soc_pct.toFixed(0)}%->${cs.target_soc_pct.toFixed(0)}% (${cs.charging_strategy}, ${cs.status})`
        );
      return ["Charging Sessions:", ...lines].join("\n");
    }

    // Allow managers (especially via WhatsApp Message Yourself self-chat) to test driver actions cleanly
    const mgrSocMatch = upper.match(/^(?:SOC|BATTERY)\s+(\d{1,3}(?:\.\d+)?)\s*%?$/);
    if (mgrSocMatch) {
      return this._handleReportSoc(user, Number(mgrSocMatch[1]), idempotencyKey);
    }
    if (/^(?:CHARGE|CHARGER|BAY)$/.test(upper)) {
      return this._handleRequestCharger(user, idempotencyKey);
    }
    const mgrDoneMatch = upper.match(/^(?:DONE|DELIVERED|COMPLETE)\s+(DEL[-_A-Z0-9]+)$/);
    if (mgrDoneMatch) {
      return this._handleDeliveryStatus(user, mgrDoneMatch[1], "COMPLETED", idempotencyKey);
    }

    return [
      `Unrecognized manager command: "${text}".`,
      buildManagerMenu(user),
    ].join("\n\n");
  }

  async _resolveDemoVehicleForUser(user) {
    let vehicles = await this.backendClient.getVehicles({ assigned_driver_id: user.id });
    if (!vehicles.length && user.role !== "DRIVER") {
      vehicles = await this.backendClient.getVehicles();
    }
    return vehicles[0] || null;
  }

  async _getActiveDriverDeliveries(driverId) {
    const all = await this.backendClient.getDeliveries({ assigned_driver_id: driverId });
    return all.filter((d) => ACTIVE_DELIVERY_STATUSES.has(d.status));
  }

  async _handleMyAssignment(user) {
    const [vehicles, deliveries] = await Promise.all([
      this.backendClient.getVehicles({ assigned_driver_id: user.id }),
      this._getActiveDriverDeliveries(user.id),
    ]);

    const veh = vehicles[0];
    const vehText = veh
      ? `EV: ${veh.reg_number} (${veh.model}) | SoC ${Number(veh.current_soc_pct).toFixed(1)}% | Status: ${veh.status}`
      : "No EV currently assigned.";

    if (deliveries.length === 0) {
      return `${vehText}\nNo active deliveries assigned right now.`;
    }

    const lines = deliveries.slice(0, 5).map(
      (d) =>
        `- ${d.order_code} [${d.status}, ${d.priority}]: ${d.pickup_address} -> ${d.drop_address} (${d.distance_km} km, ${d.payload_kg} kg)`
    );
    return [vehText, `Active Deliveries (${deliveries.length}):`, ...lines].join("\n");
  }

  async _handleReportSoc(user, socPct, idempotencyKey) {
    if (!Number.isFinite(socPct) || socPct < 0 || socPct > 100) {
      return "Invalid SoC %. Provide a value between 0 and 100 (e.g. `SOC 28`).";
    }
    const targetVeh = await this._resolveDemoVehicleForUser(user);
    if (!targetVeh) {
      return "No assigned vehicle found on your profile to update SoC.";
    }
    const actorId = targetVeh.assigned_driver_id || user.id;
    const { data, idempotencyStatus } = await this.backendClient.updateVehicleSoc({
      vehicleId: targetVeh.id,
      driverId: actorId,
      socPct,
      idempotencyKey: idempotencyKey || crypto.randomUUID(),
    });
    const suffix = idempotencyStatus === "DUPLICATE_IGNORED" ? " [DUPLICATE_IGNORED]" : "";
    let advisorNote = "";
    if (Number(data.current_soc_pct) <= 25) {
      const severityHdr =
        Number(data.current_soc_pct) < 20
          ? "CRITICAL (<20% SoC)"
          : "LOW SoC WARNING (<=25% SoC)";
      try {
        const chg = await this.backendClient.requestCharger({
          actorUserId: user.id,
          vehicleId: targetVeh.id,
        });
        advisorNote = `\n${severityHdr} — dispatch/Telegram alerted.\n${chg.data.message}`;
      } catch {
        advisorNote = `\n${severityHdr} — dispatch alerted. Reply \`CHARGE\` for nearest bay.`;
      }
    }
    return `Updated ${data.reg_number} SoC to ${Number(data.current_soc_pct).toFixed(1)}% (${data.sync_state}).${suffix}${advisorNote}`;
  }

  async _handleDeliveryStatus(user, orderCode, targetStatus, idempotencyKey) {
    const isManager = user.role === "MANAGER" || user.role === "ADMIN" || user.role === "OPERATOR";
    const driverDeliveries = isManager
      ? await this.backendClient.getDeliveries()
      : await this.backendClient.getDeliveries({ assigned_driver_id: user.id });
    let delivery = null;

    if (orderCode) {
      const want = orderCode.toUpperCase();
      delivery = driverDeliveries.find((d) => d.order_code.toUpperCase() === want) || null;
      if (!delivery) {
        return `Delivery ${want} is not assigned to ${user.name}. Reply \`1\` to view your active stops.`;
      }
    } else {
      const active = driverDeliveries.filter((d) => ACTIVE_DELIVERY_STATUSES.has(d.status));
      if (active.length === 0) {
        return "You have no active assigned deliveries.";
      }
      delivery = active[0];
    }

    const { data, idempotencyStatus } = await this.backendClient.updateDeliveryStatus({
      deliveryId: delivery.id,
      actorUserId: user.id,
      status: targetStatus,
      idempotencyKey: idempotencyKey || crypto.randomUUID(),
    });
    const suffix = idempotencyStatus === "DUPLICATE_IGNORED" ? " [DUPLICATE_IGNORED]" : "";
    return `Delivery ${data.order_code} marked ${data.status} in backend.${suffix}`;
  }

  async _handleRequestCharger(user, idempotencyKey) {
    const targetVeh = await this._resolveDemoVehicleForUser(user);
    const { data, idempotencyStatus } = await this.backendClient.requestCharger({
      actorUserId: user.id,
      vehicleId: targetVeh ? targetVeh.id : null,
      idempotencyKey: idempotencyKey || crypto.randomUUID(),
    });
    const suffix = idempotencyStatus === "DUPLICATE_IGNORED" ? " [DUPLICATE_IGNORED]" : "";
    return `${data.message}${suffix}`;
  }
}
