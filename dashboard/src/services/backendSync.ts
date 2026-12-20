import { API_BASE_URL, api } from "@/api/client";
import type { LoginResponse } from "@/api/types";
import { useAuthStore } from "@/store/authStore";
import { useDataStore, type LiveAlertEntry, type LiveAssignmentEntry, type LiveLocationEntry } from "@/store/dataStore";

let pollTimer: number | null = null;

export async function ensureBackendManagerJwt(): Promise<LoginResponse | null> {
  const state = useAuthStore.getState();
  if (state.backendToken && state.backendUser) {
    return {
      access_token: state.backendToken,
      token_type: "bearer",
      expires_in: 43200,
      user: state.backendUser,
      ed25519_public_key: "",
      ed25519_key_status: "cached",
    };
  }
  try {
    const res = await fetch(`${API_BASE_URL}/auth/extension-manager-session`, {
      method: "POST",
    });
    if (!res.ok) return null;
    const data = (await res.json()) as LoginResponse;
    useAuthStore.getState().setBackendSession(data.access_token, data.user);
    return data;
  } catch {
    return null;
  }
}

export function startBackendRealtimeSync() {
  stopBackendRealtimeSync();

  const pullFromBackend = async () => {
    const session = await ensureBackendManagerJwt();
    if (!session) return;
    try {
      const [vehicles, summary] = await Promise.all([
        api.vehicles(session.access_token),
        api.summary(session.access_token),
      ]);

      const locs: Record<string, LiveLocationEntry> = {};
      for (const v of vehicles) {
        if (typeof v.last_lat === "number" && typeof v.last_lng === "number") {
          const idKey = `DR000${v.id}`;
          locs[idKey] = {
            driverId: idKey,
            vehicleId: v.reg_number,
            latitude: v.last_lat,
            longitude: v.last_lng,
            battery_percentage: v.current_soc_pct,
            timestamp: Date.now(),
          };
        }
      }
      useDataStore.getState().setLiveLocations(locs);

      const asns: LiveAssignmentEntry[] = (summary.latest_assignments || []).map((a) => ({
        assignmentId: String(a.id ?? a.delivery_id),
        driverId: a.driver_name || `Driver-${a.driver_id ?? ""}`,
        vehicleId: a.reg_number,
        status: "ASSIGNED",
        predictedArrivalSOC: a.projected_arrival_soc_pct,
      }));
      useDataStore.getState().setLiveAssignments(asns);

      const alerts: LiveAlertEntry[] = (summary.active_alerts || []).map((al) => ({
        alertId: String(al.id),
        driverId: al.vehicle_id ? `EV-${al.vehicle_id}` : "FLEET",
        vehicleId: al.vehicle_id ? String(al.vehicle_id) : undefined,
        category: al.severity,
        message: al.message,
      }));
      useDataStore.getState().setLiveAlerts(alerts);
    } catch {
      // ignore offline backend polling noise
    }
  };

  void pullFromBackend();
  pollTimer = window.setInterval(() => void pullFromBackend(), 10000);
}

export function stopBackendRealtimeSync() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}
