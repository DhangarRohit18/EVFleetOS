import type {
  ChargingSessionItem,
  ChargingStation,
  DashboardSummary,
  Delivery,
  DriverSummary,
  LoginResponse,
  MlChargeGuardEvaluation,
  MlModelStatus,
  NotificationLogItem,
  OptimizeRequest,
  OptimizeResponse,
  QrGenerateOut,
  RouteMatrixEntry,
  SyncEventLog,
  User,
  Vehicle,
} from "./types";

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

export const WHATSAPP_BOT_URL = (
  import.meta.env.VITE_WHATSAPP_BOT_URL || "http://127.0.0.1:3100"
).replace(/\/$/, "");

const TOKEN_KEY = "evfleetos_jwt";
const USER_KEY = "evfleetos_user";

export function newUuidV4(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export function getStoredAuth(): { token: string | null; user: User | null } {
  const token = localStorage.getItem(TOKEN_KEY);
  const rawUser = localStorage.getItem(USER_KEY);
  if (!token || !rawUser) return { token: null, user: null };
  try {
    return { token, user: JSON.parse(rawUser) as User };
  } catch {
    return { token: null, user: null };
  }
}

export function storeAuth(token: string, user: User): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null,
  onUnauthorized?: () => void
): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
  });

  if (res.status === 401) {
    onUnauthorized?.();
  }

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errJson = (await res.json()) as { detail?: unknown };
      if (typeof errJson.detail === "string") {
        detail = errJson.detail;
      } else if (errJson.detail) {
        detail = JSON.stringify(errJson.detail);
      }
    } catch {
      // ignore JSON parse failure
    }
    throw new ApiError(res.status, detail);
  }

  return (await res.json()) as T;
}

export async function loginUser(email: string, password: string): Promise<LoginResponse> {
  return request<LoginResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export const api = {
  summary: (token: string, onUnauth?: () => void) =>
    request<DashboardSummary>("/dashboard/summary", {}, token, onUnauth),

  vehicles: (token: string, onUnauth?: () => void) =>
    request<Vehicle[]>("/vehicles", {}, token, onUnauth),

  createVehicle: (token: string, body: Record<string, unknown>) =>
    request<Vehicle>(
      "/vehicles",
      {
        method: "POST",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(body),
      },
      token
    ),

  updateVehicle: (token: string, id: number, body: Record<string, unknown>) =>
    request<Vehicle>(
      `/vehicles/${id}`,
      {
        method: "PATCH",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(body),
      },
      token
    ),

  deliveries: (token: string, onUnauth?: () => void) =>
    request<Delivery[]>("/deliveries", {}, token, onUnauth),

  createDelivery: (token: string, body: Record<string, unknown>) =>
    request<Delivery>(
      "/deliveries",
      {
        method: "POST",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(body),
      },
      token
    ),

  updateDelivery: (token: string, id: number, body: Record<string, unknown>) =>
    request<Delivery>(
      `/deliveries/${id}`,
      {
        method: "PATCH",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(body),
      },
      token
    ),

  stations: (token: string, onUnauth?: () => void) =>
    request<ChargingStation[]>("/stations", {}, token, onUnauth),

  drivers: (token: string, onUnauth?: () => void) =>
    request<DriverSummary[]>("/drivers", {}, token, onUnauth),

  chargingSessions: (token: string, onUnauth?: () => void) =>
    request<ChargingSessionItem[]>("/charging-sessions", {}, token, onUnauth),

  syncEvents: (token: string, onUnauth?: () => void) =>
    request<SyncEventLog[]>("/sync/events?limit=100", {}, token, onUnauth),

  notifications: (token: string, onUnauth?: () => void) =>
    request<NotificationLogItem[]>("/notifications?limit=100", {}, token, onUnauth),

  acknowledgeAlert: (token: string, alertId: number) =>
    request<{ id: number; is_acknowledged: boolean }>(
      `/alerts/${alertId}/acknowledge`,
      { method: "POST" },
      token
    ),

  cachedRouteMatrix: (token: string, onUnauth?: () => void) =>
    request<RouteMatrixEntry[]>("/route-matrix/cached?limit=300", {}, token, onUnauth),

  optimize: (token: string, payload: OptimizeRequest) =>
    request<OptimizeResponse>(
      "/optimize",
      {
        method: "POST",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(payload),
      },
      token
    ),

  generateQr: (token: string, entityType: "VEH" | "BAY", entityId: string, port?: number) => {
    const query = port ? `?port=${port}` : "";
    return request<QrGenerateOut>(
      `/qr/generate/${entityType}/${encodeURIComponent(entityId)}${query}`,
      {},
      token
    );
  },

  printableQrSheetUrl: () => `${API_BASE_URL}/qr/printable-sheet`,

  mlChargeGuardStatus: (token: string, onUnauth?: () => void) =>
    request<MlModelStatus>("/ml/charge-guard/status", {}, token, onUnauth),

  mlChargeGuardTrain: (token: string, payload: Record<string, unknown> = {}) =>
    request<MlModelStatus>(
      "/ml/charge-guard/train",
      { method: "POST", body: JSON.stringify(payload) },
      token
    ),

  mlChargeGuardPredict: (token: string, payload: Record<string, unknown>) =>
    request<MlChargeGuardEvaluation>(
      "/ml/charge-guard/predict",
      { method: "POST", body: JSON.stringify(payload) },
      token
    ),

  mlRangeStatus: (token: string, onUnauth?: () => void) =>
    request<import("./types").MlRangeStatus>("/ml/range-status", {}, token, onUnauth),

  mlRangePredict: (token: string, payload: import("./types").MlRangePredictRequest) =>
    request<import("./types").MlRangePredictOut>(
      "/ml/range-predict",
      { method: "POST", body: JSON.stringify(payload) },
      token
    ),

  telemetryAnalytics: (token: string, onUnauth?: () => void) =>
    request<import("./types").TelemetryAnalyticsOut>(
      "/ml/telemetry-analytics",
      {},
      token,
      onUnauth
    ),

  nearby: (token: string, lat: number, lng: number, radiusKm = 30) =>
    request<import("./types").NearbyResponse>(
      `/nearby?lat=${encodeURIComponent(lat)}&lng=${encodeURIComponent(lng)}&radius_km=${radiusKm}`,
      {},
      token
    ),

  whatsappStatus: (token: string) =>
    request<{
      status: string;
      qr?: string | null;
      qrDataUrl?: string | null;
      jid?: string | null;
      phone?: string | null;
      message?: string | null;
    }>("/bot/whatsapp/status", {}, token),

  whatsappRegenerate: (token: string) =>
    request<{
      status: string;
      qr?: string | null;
      qrDataUrl?: string | null;
      jid?: string | null;
      phone?: string | null;
      recentUnregisteredSenders?: Array<{
        jid: string;
        pushName?: string;
        text?: string;
        receivedAt?: string;
      }>;
      message?: string | null;
    }>("/bot/whatsapp/regenerate", { method: "POST" }, token),

  whatsappBindContact: (token: string, userId: number, target: string) =>
    request<{
      ok: boolean;
      user_id: number;
      user_name: string;
      role: string;
      bound_target: string;
      canonical_jid: string;
    }>(
      "/bot/whatsapp/bind-contact",
      { method: "POST", body: JSON.stringify({ user_id: userId, target }) },
      token
    ),
};
