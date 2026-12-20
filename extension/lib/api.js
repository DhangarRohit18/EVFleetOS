export const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";
export const DEFAULT_DASHBOARD_URL = "http://127.0.0.1:5173";

export function newUuidV4() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export async function getStorage(keys) {
  return new Promise((resolve) => {
    chrome.storage.local.get(keys, (res) => resolve(res || {}));
  });
}

export async function setStorage(obj) {
  return new Promise((resolve) => {
    chrome.storage.local.set(obj, () => resolve());
  });
}

export async function removeStorage(keys) {
  return new Promise((resolve) => {
    chrome.storage.local.remove(keys, () => resolve());
  });
}

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function apiFetch(path, options = {}, onUnauthorized = null, _retried = false) {
  const stored = await getStorage(["apiBaseUrl", "jwtToken"]);
  const baseUrl = (stored.apiBaseUrl || DEFAULT_API_BASE_URL).replace(/\/$/, "");
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (stored.jwtToken) {
    headers.set("Authorization", `Bearer ${stored.jwtToken}`);
  }

  const res = await fetch(`${baseUrl}${path}`, {
    ...options,
    headers,
  });

  if (res.status === 401 && !_retried && path !== "/auth/extension-manager-session") {
    try {
      const refreshed = await fetch(`${baseUrl}/auth/extension-manager-session`, {
        method: "POST",
      });
      if (refreshed.ok) {
        const session = await refreshed.json();
        await setStorage({
          jwtToken: session.access_token,
          userProfile: session.user,
        });
        return apiFetch(path, options, onUnauthorized, true);
      }
    } catch {
      // fall through to normal unauthorized callback
    }
    if (onUnauthorized) {
      onUnauthorized();
    }
  } else if (res.status === 401 && onUnauthorized) {
    onUnauthorized();
  }

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const json = await res.json();
      if (typeof json.detail === "string") {
        detail = json.detail;
      } else if (json.detail) {
        detail = JSON.stringify(json.detail);
      }
    } catch {
      // ignore non-JSON body
    }
    throw new ApiError(res.status, detail);
  }

  return res.json();
}

export const extensionApi = {
  autoManagerSession: () =>
    apiFetch("/auth/extension-manager-session", {
      method: "POST",
    }),

  login: (email, password) =>
    apiFetch("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),

  getSummary: (onUnauthorized) =>
    apiFetch("/dashboard/summary", {}, onUnauthorized),

  getVehicles: (onUnauthorized) =>
    apiFetch("/vehicles", {}, onUnauthorized),

  getDeliveries: (onUnauthorized) =>
    apiFetch("/deliveries", {}, onUnauthorized),

  createDelivery: (payload, onUnauthorized) =>
    apiFetch(
      "/deliveries",
      {
        method: "POST",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(payload),
      },
      onUnauthorized
    ),

  runOptimize: (payload = {}, onUnauthorized) =>
    apiFetch(
      "/optimize",
      {
        method: "POST",
        headers: { "X-Idempotency-Key": newUuidV4() },
        body: JSON.stringify(payload),
      },
      onUnauthorized
    ),

  getNearby: (lat, lng, onUnauthorized) =>
    apiFetch(
      `/nearby?lat=${encodeURIComponent(lat)}&lng=${encodeURIComponent(lng)}&radius_km=35`,
      {},
      onUnauthorized
    ),
};
