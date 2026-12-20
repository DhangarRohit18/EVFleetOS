import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE_URL, api } from "../api/client";
import type {
  ChargingSessionItem,
  ChargingStation,
  DashboardSummary,
  Delivery,
  DriverSummary,
  NotificationLogItem,
  RouteMatrixEntry,
  SyncEventLog,
  Vehicle,
} from "../api/types";

export interface FleetState {
  summary: DashboardSummary | null;
  vehicles: Vehicle[];
  deliveries: Delivery[];
  stations: ChargingStation[];
  drivers: DriverSummary[];
  chargingSessions: ChargingSessionItem[];
  syncEvents: SyncEventLog[];
  notifications: NotificationLogItem[];
  routeMatrix: RouteMatrixEntry[];
}

export type TransportMode = "WS_LIVE" | "POLLING_3S" | "CONNECTING";

export function useFleetData(token: string | null, onUnauthorized: () => void) {
  const [data, setData] = useState<FleetState>({
    summary: null,
    vehicles: [],
    deliveries: [],
    stations: [],
    drivers: [],
    chargingSessions: [],
    syncEvents: [],
    notifications: [],
    routeMatrix: [],
  });
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [transport, setTransport] = useState<TransportMode>("CONNECTING");
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null);

  const inFlightRef = useRef(false);

  const refresh = useCallback(
    async (isInitial = false) => {
      if (!token || inFlightRef.current) return;
      inFlightRef.current = true;
      if (isInitial) {
        setLoading(true);
      } else {
        setRefreshing(true);
      }
      try {
        const [
          summary,
          vehicles,
          deliveries,
          stations,
          drivers,
          chargingSessions,
          syncEvents,
          notifications,
          routeMatrix,
        ] = await Promise.all([
          api.summary(token, onUnauthorized),
          api.vehicles(token, onUnauthorized),
          api.deliveries(token, onUnauthorized),
          api.stations(token, onUnauthorized),
          api.drivers(token, onUnauthorized),
          api.chargingSessions(token, onUnauthorized),
          api.syncEvents(token, onUnauthorized),
          api.notifications(token, onUnauthorized),
          api.cachedRouteMatrix(token, onUnauthorized),
        ]);

        setData({
          summary,
          vehicles,
          deliveries,
          stations,
          drivers,
          chargingSessions,
          syncEvents,
          notifications,
          routeMatrix,
        });
        setError(null);
        setLastUpdatedAt(new Date());
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load fleet telemetry.");
      } finally {
        setLoading(false);
        setRefreshing(false);
        inFlightRef.current = false;
      }
    },
    [token, onUnauthorized]
  );

  useEffect(() => {
    if (!token) return;
    void refresh(true);

    let ws: WebSocket | null = null;
    let pollTimer: number | null = null;
    let closed = false;

    const startPollingFallback = () => {
      if (pollTimer !== null || closed) return;
      setTransport("POLLING_3S");
      pollTimer = window.setInterval(() => {
        void refresh(false);
      }, 3000);
    };

    try {
      const wsBase = API_BASE_URL.replace(/^http/, "ws");
      ws = new WebSocket(`${wsBase}/ws/fleet?token=${encodeURIComponent(token)}`);
      ws.onopen = () => {
        if (closed) return;
        setTransport("WS_LIVE");
        if (pollTimer !== null) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
      };
      ws.onmessage = () => {
        if (!closed) {
          void refresh(false);
        }
      };
      ws.onerror = () => {
        if (!closed) startPollingFallback();
      };
      ws.onclose = () => {
        if (!closed) startPollingFallback();
      };
    } catch {
      startPollingFallback();
    }

    return () => {
      closed = true;
      if (ws) ws.close();
      if (pollTimer !== null) clearInterval(pollTimer);
    };
  }, [token, refresh]);

  return { data, loading, refreshing, error, transport, lastUpdatedAt, refresh };
}
