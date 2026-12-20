import { create } from "zustand";
import type { Manager, Driver, TripRecord, HierarchyEntry } from "@/types/voltfleet";

export interface LiveLocationEntry {
  driverId: string;
  driver_id?: string;
  vehicleId?: string;
  vehicle_id?: string;
  assignmentId?: string;
  latitude: number;
  longitude: number;
  speed_kmph?: number;
  battery_percentage?: number;
  batterySOC?: number;
  timestamp: number;
}

export interface LiveAssignmentEntry {
  assignmentId: string;
  driverId: string;
  driver_id?: string;
  vehicleId: string;
  status: string;
  totalDistanceKm?: number;
  estimatedDurationMinutes?: number;
  predictedArrivalSOC?: number;
}

export interface LiveAlertEntry {
  alertId: string;
  driverId: string;
  vehicleId?: string;
  category: string;
  reason?: string;
  message: string;
}

interface DataState {
  managers: Manager[];
  drivers: Driver[];
  trips: TripRecord[];
  hierarchy: HierarchyEntry[];
  liveLocations: Record<string, LiveLocationEntry>;
  liveAssignments: LiveAssignmentEntry[];
  liveAlerts: LiveAlertEntry[];
  loaded: boolean;
  loadProgress: number;
  loadStatus: string;
  setManagers: (d: Manager[]) => void;
  setDrivers: (d: Driver[]) => void;
  setTrips: (d: TripRecord[]) => void;
  setHierarchy: (d: HierarchyEntry[]) => void;
  setLiveLocations: (locs: Record<string, LiveLocationEntry>) => void;
  setLiveAssignments: (asns: LiveAssignmentEntry[]) => void;
  setLiveAlerts: (alerts: LiveAlertEntry[]) => void;
  setLoaded: (v: boolean) => void;
  setProgress: (n: number, s: string) => void;
  getManagerDrivers: (managerId: string) => Driver[];
  getManagerTrips: (managerId: string) => TripRecord[];
  getDriverTrips: (driverId: string) => TripRecord[];
}

export const useDataStore = create<DataState>((set, get) => ({
  managers: [],
  drivers: [],
  trips: [],
  hierarchy: [],
  liveLocations: {},
  liveAssignments: [],
  liveAlerts: [],
  loaded: false,
  loadProgress: 0,
  loadStatus: "Initialising...",
  setManagers: (d) => set({ managers: d }),
  setDrivers: (d) => set({ drivers: d }),
  setTrips: (d) => set({ trips: d }),
  setHierarchy: (d) => set({ hierarchy: d }),
  setLiveLocations: (liveLocations) =>
    set((state) => {
      const updatedTrips = state.trips.map((t) => {
        const live = liveLocations[t.driver_id] || liveLocations[t.user_id];
        if (!live) return t;
        return {
          ...t,
          latitude: live.latitude ?? t.latitude,
          longitude: live.longitude ?? t.longitude,
          speed_kmph: live.speed_kmph ?? t.speed_kmph,
          battery_percentage: live.battery_percentage ?? live.batterySOC ?? t.battery_percentage,
        };
      });
      return { liveLocations, trips: updatedTrips };
    }),
  setLiveAssignments: (liveAssignments) => set({ liveAssignments }),
  setLiveAlerts: (liveAlerts) => set({ liveAlerts }),
  setLoaded: (v) => set({ loaded: v }),
  setProgress: (n, s) => set({ loadProgress: n, loadStatus: s }),

  getManagerDrivers: (managerId) =>
    get().drivers.filter((d) => d.fleet_manager_id === managerId),

  getManagerTrips: (managerId) =>
    get().trips.filter((t) => t.fleet_manager_id === managerId),

  getDriverTrips: (driverId) =>
    get().trips.filter((t) => t.driver_id === driverId),
}));
