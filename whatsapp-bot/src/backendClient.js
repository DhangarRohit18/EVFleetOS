import crypto from "node:crypto";

export class BackendApiError extends Error {
  constructor(status, detail) {
    super(detail || `Backend request failed (${status})`);
    this.name = "BackendApiError";
    this.status = status;
    this.detail = detail;
  }
}

export class BackendClient {
  constructor({ baseUrl, botApiKey, fetchImpl = globalThis.fetch }) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.botApiKey = botApiKey;
    this.fetchImpl = fetchImpl;
  }

  async _request(path, { method = "GET", params = null, jsonBody = undefined, actAsUserId = null, idempotencyKey = null } = {}) {
    const url = new URL(`${this.baseUrl}${path}`);
    if (params) {
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined && v !== null && v !== "") {
          url.searchParams.set(k, String(v));
        }
      }
    }

    const headers = {
      "X-Bot-Api-Key": this.botApiKey,
    };
    if (actAsUserId !== null && actAsUserId !== undefined) {
      headers["X-Bot-User-Id"] = String(actAsUserId);
    }
    if (idempotencyKey) {
      headers["X-Idempotency-Key"] = String(idempotencyKey);
    }
    if (jsonBody !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    const resp = await this.fetchImpl(url.toString(), {
      method,
      headers,
      body: jsonBody !== undefined ? JSON.stringify(jsonBody) : undefined,
    });

    const text = await resp.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }

    if (!resp.ok) {
      const detail =
        (data && typeof data === "object" && (data.detail || data.message)) ||
        (typeof data === "string" && data) ||
        `HTTP ${resp.status}`;
      throw new BackendApiError(resp.status, String(detail));
    }

    return {
      data,
      idempotencyStatus: resp.headers?.get?.("x-idempotency-status") || null,
    };
  }

  async resolveUser({ whatsappJid = null, whatsappLid = null, phone = null } = {}) {
    try {
      const { data } = await this._request("/bot/users/resolve", {
        params: {
          whatsapp_jid: whatsappJid,
          whatsapp_lid: whatsappLid,
          phone,
        },
      });
      return data;
    } catch (err) {
      if (err instanceof BackendApiError && err.status === 404) {
        return null;
      }
      throw err;
    }
  }

  async resolveDemoDriver() {
    try {
      const { data } = await this._request("/bot/users/demo-driver");
      return data;
    } catch (err) {
      if (err instanceof BackendApiError && (err.status === 404 || err.status === 403)) {
        return null;
      }
      throw err;
    }
  }

  async bindWhatsAppLid({ lidJid, pnJid = null, phone = null }) {
    const { data } = await this._request("/bot/whatsapp/bind-lid", {
      method: "POST",
      jsonBody: {
        lid_jid: lidJid,
        pn_jid: pnJid,
        phone,
      },
    });
    return data;
  }

  async registerOwner({ pnJid, lidJid = null }) {
    const { data } = await this._request("/bot/whatsapp/register-owner", {
      method: "POST",
      jsonBody: {
        pn_jid: pnJid,
        lid_jid: lidJid,
      },
    });
    return data;
  }

  async getDashboardSummary() {
    const { data } = await this._request("/dashboard/summary");
    return data;
  }

  async getVehicles(params = {}) {
    const { data } = await this._request("/vehicles", { params });
    return data;
  }

  async getDeliveries(params = {}) {
    const { data } = await this._request("/deliveries", { params });
    return data;
  }

  async getChargingSessions(params = {}) {
    const { data } = await this._request("/charging-sessions", { params });
    return data;
  }

  async updateVehicleSoc({ vehicleId, driverId, socPct, idempotencyKey = crypto.randomUUID() }) {
    return this._request(`/vehicles/${vehicleId}`, {
      method: "PATCH",
      actAsUserId: driverId,
      idempotencyKey,
      jsonBody: {
        current_soc_pct: socPct,
        data_source: "DEVICE",
        sync_state: "LIVE",
        idempotency_key: idempotencyKey,
      },
    });
  }

  async updateDeliveryStatus({ deliveryId, actorUserId, status, idempotencyKey = crypto.randomUUID() }) {
    return this._request(`/deliveries/${deliveryId}`, {
      method: "PATCH",
      actAsUserId: actorUserId,
      idempotencyKey,
      jsonBody: {
        status,
        idempotency_key: idempotencyKey,
      },
    });
  }

  async requestCharger({ actorUserId, vehicleId = null, note = null, idempotencyKey = crypto.randomUUID() }) {
    return this._request("/bot/charger-request", {
      method: "POST",
      actAsUserId: actorUserId,
      idempotencyKey,
      jsonBody: {
        vehicle_id: vehicleId,
        note,
        idempotency_key: idempotencyKey,
      },
    });
  }

  async runOptimize({ actorUserId = null, idempotencyKey = crypto.randomUUID() } = {}) {
    return this._request("/optimize", {
      method: "POST",
      actAsUserId: actorUserId,
      idempotencyKey,
      jsonBody: {
        idempotency_key: idempotencyKey,
      },
    });
  }

  async getPendingNotifications(limit = 20) {
    const { data } = await this._request("/bot/notifications/pending", {
      params: { channel: "WHATSAPP", limit },
    });
    return data;
  }

  async ackNotification(notificationId, { deliveryStatus, recipient = null }) {
    const { data } = await this._request(`/bot/notifications/${notificationId}/ack`, {
      method: "POST",
      jsonBody: {
        delivery_status: deliveryStatus,
        recipient,
      },
    });
    return data;
  }

  async logNotification({ recipient, message, deliveryStatus = "SENT", userId = null, alertId = null }) {
    const { data } = await this._request("/bot/notifications/log", {
      method: "POST",
      jsonBody: {
        channel: "WHATSAPP",
        recipient: String(recipient).slice(0, 128),
        message,
        delivery_status: deliveryStatus,
        user_id: userId,
        alert_id: alertId,
      },
    });
    return data;
  }
}
