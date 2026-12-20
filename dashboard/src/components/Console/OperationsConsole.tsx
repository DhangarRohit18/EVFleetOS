import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Bell,
  Brain,
  Check,
  ExternalLink,
  Filter,
  MessageSquare,
  Plus,
  QrCode,
  RefreshCw,
  Truck,
  Users,
} from "lucide-react";
import { api } from "../../api/client";
import type {
  AlertItem,
  ChargingStation,
  Delivery,
  DeliveryStatus,
  DriverSummary,
  NotificationLogItem,
  QrGenerateOut,
  SyncEventLog,
  UserRole,
  Vehicle,
  VehicleStatus,
} from "../../api/types";
import { MlChargeGuardTab } from "./MlChargeGuardTab";
import { WhatsAppContactBinder } from "./WhatsAppContactBinder";
import { WhatsAppPairingModal } from "./WhatsAppPairingModal";

interface OperationsConsoleProps {
  token: string;
  userRole: UserRole;
  vehicles: Vehicle[];
  deliveries: Delivery[];
  drivers: DriverSummary[];
  stations: ChargingStation[];
  syncEvents: SyncEventLog[];
  activeAlerts: AlertItem[];
  notifications: NotificationLogItem[];
  forcedMainTab?: MainTab;
  forcedCrudSubTab?: CrudSubTab;
  hideHeaderTabs?: boolean;
  onMutated: () => Promise<void>;
}

type MainTab = "CRUD" | "QR" | "BOTS" | "ML";
type CrudSubTab = "DELIVERIES" | "VEHICLES" | "DRIVERS";

export const OperationsConsole: React.FC<OperationsConsoleProps> = ({
  token,
  userRole,
  vehicles,
  deliveries,
  drivers,
  stations,
  syncEvents,
  activeAlerts,
  notifications,
  forcedMainTab,
  forcedCrudSubTab,
  hideHeaderTabs = false,
  onMutated,
}) => {
  const [mainTab, setMainTab] = useState<MainTab>(forcedMainTab ?? "CRUD");
  const [crudSubTab, setCrudSubTab] = useState<CrudSubTab>(forcedCrudSubTab ?? "DELIVERIES");

  useEffect(() => {
    if (forcedMainTab) setMainTab(forcedMainTab);
  }, [forcedMainTab]);

  useEffect(() => {
    if (forcedCrudSubTab) setCrudSubTab(forcedCrudSubTab);
  }, [forcedCrudSubTab]);
  const [vehicleViewMode, setVehicleViewMode] = useState<"CARDS" | "TABLE">("CARDS");
  const [extensionOnly, setExtensionOnly] = useState(false);
  const [channelFilter, setChannelFilter] = useState<string>("ALL");

  // CRUD Creation States
  const [showNewDelivery, setShowNewDelivery] = useState(false);
  const [delOrderCode, setDelOrderCode] = useState("");
  const [delPickup, setDelPickup] = useState("Koramangala Depot");
  const [delDrop, setDelDrop] = useState("Indiranagar 100ft Rd");
  const [delPayload, setDelPayload] = useState("350");
  const [delVehicleId, setDelVehicleId] = useState<string>("");

  const [showNewVehicle, setShowNewVehicle] = useState(false);
  const [vehReg, setVehReg] = useState("");
  const [vehModel, setVehModel] = useState("Tata Ace EV");
  const [vehCap, setVehCap] = useState("21.3");
  const [vehSoc, setVehSoc] = useState("85");
  const [vehSoh, setVehSoh] = useState("98");
  const [vehPayload, setVehPayload] = useState("600");

  const [busyAction, setBusyAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  // QR Control Center State
  const [qrKind, setQrKind] = useState<"VEH" | "BAY">("VEH");
  const [qrVehRef, setQrVehRef] = useState("EV-01");
  const [qrStationRef, setQrStationRef] = useState("1");
  const [qrPort, setQrPort] = useState(1);
  const [qrResult, setQrResult] = useState<QrGenerateOut | null>(null);
  const [qrLoading, setQrLoading] = useState(false);

  // WhatsApp Pairing Modal
  const [showWaModal, setShowWaModal] = useState(false);

  const canManageOps = userRole === "ADMIN" || userRole === "MANAGER" || userRole === "OPERATOR";
  const isManager = userRole === "ADMIN" || userRole === "MANAGER";

  const extensionCount = useMemo(
    () => deliveries.filter((d) => d.source_channel === "EXTENSION").length,
    [deliveries]
  );

  const filteredDeliveries = useMemo(() => {
    if (!extensionOnly) return deliveries;
    return deliveries.filter((d) => d.source_channel === "EXTENSION");
  }, [deliveries, extensionOnly]);

  const filteredNotifications = useMemo(() => {
    if (channelFilter === "ALL") return notifications;
    return notifications.filter((n) => n.channel === channelFilter);
  }, [notifications, channelFilter]);

  const conflictAlerts = useMemo(
    () =>
      activeAlerts.filter(
        (a) => a.message.includes("CONFLICT") || a.severity === "CRITICAL" || a.severity === "WARNING"
      ),
    [activeAlerts]
  );

  const handleCreateDelivery = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyAction(true);
    setActionError(null);
    try {
      const now = new Date();
      const created = await api.createDelivery(token, {
        order_code: delOrderCode.trim() || `ORD-${Math.floor(10000 + Math.random() * 89999)}`,
        pickup_address: delPickup.trim(),
        pickup_lat: 12.9352,
        pickup_lng: 77.6245,
        drop_address: delDrop.trim(),
        drop_lat: 12.9784,
        drop_lng: 77.6408,
        distance_km: 18.4,
        est_duration_min: 38,
        elevation_gain_m: 48,
        payload_kg: Number(delPayload) || 350,
        window_start: new Date(now.getTime() + 15 * 60_000).toISOString(),
        window_end: new Date(now.getTime() + 120 * 60_000).toISOString(),
        priority: "NORMAL",
        assigned_vehicle_id: delVehicleId ? Number(delVehicleId) : null,
        source_channel: "DASHBOARD",
      });
      if (created.ml_charge_assessment?.should_delay) {
        setActionError(
          `ML Charge Guard automatically marked ${created.order_code} DELAYED: ${created.ml_charge_assessment.reason_text}`
        );
      }
      setShowNewDelivery(false);
      setDelOrderCode("");
      setDelVehicleId("");
      await onMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to create delivery.");
    } finally {
      setBusyAction(false);
    }
  };

  const handleDeliveryStatusChange = async (id: number, status: DeliveryStatus) => {
    setBusyAction(true);
    setActionError(null);
    try {
      await api.updateDelivery(token, id, { status });
      await onMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to update delivery.");
    } finally {
      setBusyAction(false);
    }
  };

  const handleCreateVehicle = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyAction(true);
    setActionError(null);
    try {
      await api.createVehicle(token, {
        reg_number: vehReg.trim(),
        model: vehModel.trim(),
        battery_capacity_kwh: Number(vehCap) || 21.3,
        current_soc_pct: Number(vehSoc) || 85,
        soh_pct: Number(vehSoh) || 98,
        base_wh_per_km: 150,
        min_reserve_soc_pct: 15,
        max_payload_kg: Number(vehPayload) || 600,
        max_ac_kw: 7.4,
        max_dc_kw: 30,
        last_lat: 12.9352,
        last_lng: 77.6245,
        data_source: "SIMULATED",
        sync_state: "LIVE",
      });
      setShowNewVehicle(false);
      setVehReg("");
      await onMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to register vehicle.");
    } finally {
      setBusyAction(false);
    }
  };

  const handleVehicleStatusChange = async (id: number, status: VehicleStatus) => {
    setBusyAction(true);
    setActionError(null);
    try {
      await api.updateVehicle(token, id, { status });
      await onMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to update vehicle.");
    } finally {
      setBusyAction(false);
    }
  };

  const handleVehicleSyncToggle = async (veh: Vehicle) => {
    setBusyAction(true);
    setActionError(null);
    const nextState = veh.sync_state === "LIVE" ? "OFFLINE_CACHED" : "LIVE";
    try {
      await api.updateVehicle(token, veh.id, { sync_state: nextState });
      await onMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to toggle vehicle sync state.");
    } finally {
      setBusyAction(false);
    }
  };

  const handleGenerateQr = async () => {
    setQrLoading(true);
    setActionError(null);
    try {
      const entityId = qrKind === "VEH" ? qrVehRef : qrStationRef;
      const res = await api.generateQr(
        token,
        qrKind,
        entityId,
        qrKind === "BAY" ? qrPort : undefined
      );
      setQrResult(res);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "QR generation failed.");
    } finally {
      setQrLoading(false);
    }
  };

  const handleAckAlert = async (alertId: number) => {
    setBusyAction(true);
    try {
      await api.acknowledgeAlert(token, alertId);
      await onMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to acknowledge alert.");
    } finally {
      setBusyAction(false);
    }
  };

  return (
    <section className="rounded-2xl border border-[#3A4268] bg-surface overflow-hidden">
      {/* Main Console Tab Header */}
      {!hideHeaderTabs && (
        <div className="border-b border-[#3A4268] px-4 pt-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setMainTab("CRUD")}
            className={`px-3.5 py-2 text-xs font-semibold border-b-2 transition inline-flex items-center gap-1.5 ${
              mainTab === "CRUD"
                ? "border-emerald-400 text-emerald-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Truck className="w-3.5 h-3.5" />
            <span>Vehicles, Drivers &amp; Deliveries</span>
          </button>

          <button
            type="button"
            onClick={() => setMainTab("QR")}
            className={`px-3.5 py-2 text-xs font-semibold border-b-2 transition inline-flex items-center gap-1.5 ${
              mainTab === "QR"
                ? "border-emerald-400 text-emerald-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <QrCode className="w-3.5 h-3.5" />
            <span>QR Control Center</span>
            {conflictAlerts.length > 0 && (
              <span className="rounded-full bg-rose-500/25 px-1.5 py-0.5 text-[10px] text-rose-300 font-mono">
                {conflictAlerts.length}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setMainTab("BOTS")}
            className={`px-3.5 py-2 text-xs font-semibold border-b-2 transition inline-flex items-center gap-1.5 ${
              mainTab === "BOTS"
                ? "border-emerald-400 text-emerald-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span>Bot Hub</span>
          </button>

          <button
            type="button"
            onClick={() => setMainTab("ML")}
            className={`px-3.5 py-2 text-xs font-semibold border-b-2 transition inline-flex items-center gap-1.5 ${
              mainTab === "ML"
                ? "border-emerald-400 text-emerald-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Brain className="w-3.5 h-3.5" />
            <span>ML Charge Guard</span>
          </button>
        </div>

        <span className="text-[11px] text-slate-500 pb-2">
          Role View:{" "}
          <strong className="text-slate-300">
            {isManager ? "MANAGER (Full Governance)" : `${userRole} (Field Ops)`}
          </strong>
        </span>
      </div>
      )}

      {actionError && (
        <div className="m-4 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}

      {/* TAB 1: CRUD */}
      {mainTab === "CRUD" && (
        <div className="p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              {(["DELIVERIES", "VEHICLES", "DRIVERS"] as CrudSubTab[]).map((sub) => (
                <button
                  key={sub}
                  type="button"
                  onClick={() => setCrudSubTab(sub)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    crudSubTab === sub
                      ? "bg-panel text-white border border-slate-600"
                      : "bg-obsidian text-slate-400 hover:text-slate-200 border border-slate-800"
                  }`}
                >
                  {sub === "DELIVERIES"
                    ? `Deliveries (${deliveries.length})`
                    : sub === "VEHICLES"
                      ? `Vehicles (${vehicles.length})`
                      : `Drivers (${drivers.length})`}
                </button>
              ))}
            </div>

            {crudSubTab === "DELIVERIES" && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setExtensionOnly((v) => !v)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition ${
                    extensionOnly
                      ? "border-cyan-400 bg-cyan-500/20 text-cyan-200"
                      : "border-slate-700 bg-obsidian text-slate-300 hover:border-slate-500"
                  }`}
                >
                  <Filter className="w-3 h-3" />
                  <span>Extension Imports</span>
                  <span className="rounded-full bg-slate-800 px-1.5 py-0.5 text-[10px] font-mono">
                    {extensionCount}
                  </span>
                </button>

                {canManageOps && (
                  <button
                    type="button"
                    onClick={() => setShowNewDelivery((v) => !v)}
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    <Plus className="w-3.5 h-3.5" /> New Delivery
                  </button>
                )}
              </div>
            )}

            {crudSubTab === "VEHICLES" && isManager && (
              <button
                type="button"
                onClick={() => setShowNewVehicle((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-white"
              >
                <Plus className="w-3.5 h-3.5" /> Register EV
              </button>
            )}
          </div>

          {showNewDelivery && crudSubTab === "DELIVERIES" && (
            <form
              onSubmit={handleCreateDelivery}
              className="rounded-lg border border-slate-700 bg-obsidian p-3 grid grid-cols-2 lg:grid-cols-6 gap-2.5 text-xs"
            >
              <input
                type="text"
                placeholder="Order Code (auto)"
                value={delOrderCode}
                onChange={(e) => setDelOrderCode(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
              />
              <input
                type="text"
                required
                placeholder="Pickup Address"
                value={delPickup}
                onChange={(e) => setDelPickup(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
              />
              <input
                type="text"
                required
                placeholder="Drop Address"
                value={delDrop}
                onChange={(e) => setDelDrop(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
              />
              <input
                type="number"
                required
                min="1"
                placeholder="Payload kg"
                value={delPayload}
                onChange={(e) => setDelPayload(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
              />
              <select
                value={delVehicleId}
                onChange={(e) => setDelVehicleId(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
                title="Optional EV pre-assignment (triggers ML Charge-Delay Guard)"
              >
                <option value="">Auto via Optimizer</option>
                {vehicles.map((v) => (
                  <option key={v.id} value={String(v.id)}>
                    {v.reg_number} ({v.current_soc_pct.toFixed(0)}% SoC)
                  </option>
                ))}
              </select>
              <button
                type="submit"
                disabled={busyAction}
                className="rounded bg-cyan-600 hover:bg-cyan-500 font-semibold text-white px-3 py-1.5"
              >
                Save Delivery
              </button>
            </form>
          )}

          {showNewVehicle && crudSubTab === "VEHICLES" && (
            <form
              onSubmit={handleCreateVehicle}
              className="rounded-lg border border-slate-700 bg-obsidian p-3 grid grid-cols-2 lg:grid-cols-7 gap-2 text-xs"
            >
              <input
                type="text"
                required
                placeholder="Reg (KA-01-EV-...)"
                value={vehReg}
                onChange={(e) => setVehReg(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
              />
              <input
                type="text"
                required
                placeholder="Model"
                value={vehModel}
                onChange={(e) => setVehModel(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
              />
              <input
                type="number"
                step="0.1"
                placeholder="kWh"
                value={vehCap}
                onChange={(e) => setVehCap(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
              />
              <input
                type="number"
                placeholder="SoC %"
                value={vehSoc}
                onChange={(e) => setVehSoc(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
              />
              <input
                type="number"
                placeholder="SoH %"
                value={vehSoh}
                onChange={(e) => setVehSoh(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
              />
              <input
                type="number"
                placeholder="Max kg"
                value={vehPayload}
                onChange={(e) => setVehPayload(e.target.value)}
                className="rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
              />
              <button
                type="submit"
                disabled={busyAction}
                className="rounded bg-cyan-600 hover:bg-cyan-500 font-semibold text-white px-3 py-1.5"
              >
                Save EV
              </button>
            </form>
          )}

          {/* Deliveries Table */}
          {crudSubTab === "DELIVERIES" && (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="py-2 pr-3">Order</th>
                    <th className="py-2 pr-3">Route</th>
                    <th className="py-2 pr-3">Payload / Dist</th>
                    <th className="py-2 pr-3">Priority</th>
                    <th className="py-2 pr-3">Channel</th>
                    <th className="py-2 pr-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {filteredDeliveries.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-slate-400">
                        No deliveries matching current filter.
                      </td>
                    </tr>
                  ) : (
                    filteredDeliveries.map((d) => (
                      <tr key={d.id} className="hover:bg-obsidian/50">
                        <td className="py-2 pr-3 font-mono font-semibold text-white">
                          {d.order_code}
                          {d.ml_charge_assessment?.should_delay && (
                            <div
                              className="text-[10px] font-normal text-amber-300 max-w-xs truncate"
                              title={d.ml_charge_assessment.reason_text}
                            >
                              ML Delay ({(d.ml_charge_assessment.delay_probability * 100).toFixed(0)}%)
                            </div>
                          )}
                        </td>
                        <td className="py-2 pr-3 text-slate-300">
                          {d.pickup_address} → {d.drop_address}
                        </td>
                        <td className="py-2 pr-3 font-mono text-slate-300">
                          {d.payload_kg} kg · {d.distance_km} km
                        </td>
                        <td className="py-2 pr-3">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                              d.priority === "URGENT"
                                ? "bg-rose-500/20 text-rose-300"
                                : d.priority === "NORMAL"
                                  ? "bg-slate-800 text-slate-300"
                                  : "bg-slate-800/60 text-slate-400"
                            }`}
                          >
                            {d.priority}
                          </span>
                        </td>
                        <td className="py-2 pr-3">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-mono ${
                              d.source_channel === "EXTENSION"
                                ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/30"
                                : "bg-slate-800 text-slate-300"
                            }`}
                          >
                            {d.source_channel}
                          </span>
                        </td>
                        <td className="py-2 pr-3">
                          <select
                            disabled={!canManageOps || busyAction}
                            value={d.status}
                            onChange={(e) =>
                              handleDeliveryStatusChange(
                                d.id,
                                e.target.value as DeliveryStatus
                              )
                            }
                            className="rounded border border-slate-700 bg-obsidian px-2 py-1 text-[11px] text-slate-200"
                          >
                            {[
                              "PENDING",
                              "ASSIGNED",
                              "ACCEPTED",
                              "IN_PROGRESS",
                              "COMPLETED",
                              "DELAYED",
                              "CANCELLED",
                            ].map((st) => (
                              <option key={st} value={st}>
                                {st}
                              </option>
                            ))}
                          </select>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}

          {/* Vehicles View (EVApp Card Grid + Dense Table Toggle) */}
          {crudSubTab === "VEHICLES" && (
            <div className="space-y-3">
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span>
                  Fleet Telemetry View ({vehicles.length} EVs · EVApp Battery Card Grid)
                </span>
                <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-obsidian p-0.5">
                  <button
                    type="button"
                    onClick={() => setVehicleViewMode("CARDS")}
                    className={`rounded px-2.5 py-1 font-semibold transition ${
                      vehicleViewMode === "CARDS"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    EVApp Cards
                  </button>
                  <button
                    type="button"
                    onClick={() => setVehicleViewMode("TABLE")}
                    className={`rounded px-2.5 py-1 font-semibold transition ${
                      vehicleViewMode === "TABLE"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    Table
                  </button>
                </div>
              </div>

              {vehicleViewMode === "CARDS" ? (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-3">
                  {vehicles.map((v) => {
                    const socPct = Math.max(0, Math.min(100, v.current_soc_pct));
                    const barColor =
                      socPct > 50 ? "#10b981" : socPct >= 20 ? "#f59e0b" : "#ef4444";
                    const drv = drivers.find((d) => d.id === v.assigned_driver_id);
                    return (
                      <div
                        key={v.id}
                        className="relative overflow-hidden rounded-xl border border-slate-800 bg-obsidian p-3.5 space-y-2.5"
                      >
                        <div
                          className="absolute top-0 left-0 right-0 h-1"
                          style={{
                            background: `linear-gradient(90deg, ${barColor}, transparent)`,
                          }}
                        />
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <div className="font-mono text-xs font-bold text-emerald-300">
                              {v.reg_number}
                            </div>
                            <div className="text-xs font-semibold text-white truncate max-w-[140px]">
                              {v.model}
                            </div>
                          </div>
                          <select
                            disabled={!canManageOps || busyAction}
                            value={v.status}
                            onChange={(e) =>
                              handleVehicleStatusChange(v.id, e.target.value as VehicleStatus)
                            }
                            className="rounded border border-slate-700 bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-slate-200"
                          >
                            {["AVAILABLE", "ON_TRIP", "CHARGING", "MAINTENANCE"].map((st) => (
                              <option key={st} value={st}>
                                {st}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div>
                          <div className="flex justify-between text-[11px] mb-1">
                            <span className="text-slate-400">Battery SoC</span>
                            <span className="font-mono font-bold" style={{ color: barColor }}>
                              {v.current_soc_pct.toFixed(1)}%
                            </span>
                          </div>
                          <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
                            <div
                              className="h-full rounded-full transition-all"
                              style={{ width: `${socPct}%`, backgroundColor: barColor }}
                            />
                          </div>
                        </div>

                        <div className="grid grid-cols-2 gap-1.5 text-[10px]">
                          <div className="rounded bg-surface/70 px-2 py-1">
                            <div className="text-slate-400">Pack</div>
                            <div className="font-mono font-semibold text-slate-200">
                              {v.battery_capacity_kwh} kWh
                            </div>
                          </div>
                          <div className="rounded bg-surface/70 px-2 py-1">
                            <div className="text-slate-400">Driver</div>
                            <div className="font-semibold text-slate-200 truncate">
                              {drv?.name.split(" ")[0] || "Pool"}
                            </div>
                          </div>
                          <div className="rounded bg-surface/70 px-2 py-1">
                            <div className="text-slate-400">Payload</div>
                            <div className="font-mono font-semibold text-slate-200">
                              {v.max_payload_kg} kg
                            </div>
                          </div>
                          <div className="rounded bg-surface/70 px-2 py-1">
                            <div className="text-slate-400">AC / DC</div>
                            <div className="font-mono font-semibold text-cyan-300">
                              {v.max_ac_kw}/{v.max_dc_kw} kW
                            </div>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-1 pt-0.5 text-[10px]">
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-300">
                            SoH {v.soh_pct.toFixed(0)}%
                          </span>
                          <button
                            type="button"
                            disabled={!canManageOps || busyAction}
                            onClick={() => handleVehicleSyncToggle(v)}
                            className={`rounded px-1.5 py-0.5 font-mono font-semibold ${
                              v.sync_state === "OFFLINE_CACHED"
                                ? "bg-amber-500/20 text-amber-300 border border-dashed border-amber-400/50"
                                : "bg-emerald-500/15 text-emerald-300"
                            }`}
                          >
                            {v.sync_state} · {v.data_source}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-800 text-slate-400">
                      <tr>
                        <th className="py-2 pr-3">Reg / Model</th>
                        <th className="py-2 pr-3">Battery / SoC / SoH</th>
                        <th className="py-2 pr-3">Payload / AC / DC</th>
                        <th className="py-2 pr-3">Telemetry Source</th>
                        <th className="py-2 pr-3">Sync State</th>
                        <th className="py-2 pr-3">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {vehicles.map((v) => (
                        <tr key={v.id} className="hover:bg-obsidian/50">
                          <td className="py-2 pr-3">
                            <div className="font-mono font-bold text-white">{v.reg_number}</div>
                            <div className="text-[11px] text-slate-400">{v.model}</div>
                          </td>
                          <td className="py-2 pr-3 font-mono text-slate-200">
                            {v.battery_capacity_kwh} kWh ·{" "}
                            <span
                              className={
                                v.current_soc_pct < 20
                                  ? "text-rose-400"
                                  : v.current_soc_pct <= 50
                                    ? "text-amber-300"
                                    : "text-emerald-400"
                              }
                            >
                              {v.current_soc_pct.toFixed(1)}%
                            </span>{" "}
                            · SoH {v.soh_pct.toFixed(1)}%
                          </td>
                          <td className="py-2 pr-3 font-mono text-slate-300">
                            {v.max_payload_kg} kg · {v.max_ac_kw}/{v.max_dc_kw} kW
                          </td>
                          <td className="py-2 pr-3">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                v.data_source === "DEVICE"
                                  ? "bg-emerald-500/20 text-emerald-300"
                                  : "bg-amber-500/15 text-amber-300"
                              }`}
                            >
                              {v.data_source}
                            </span>
                          </td>
                          <td className="py-2 pr-3">
                            <button
                              type="button"
                              disabled={!canManageOps || busyAction}
                              onClick={() => handleVehicleSyncToggle(v)}
                              title={
                                canManageOps
                                  ? "Click to toggle LIVE / OFFLINE_CACHED state"
                                  : undefined
                              }
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold transition ${
                                v.sync_state === "OFFLINE_CACHED"
                                  ? "bg-amber-500/20 text-amber-300 border border-dashed border-amber-400/50 hover:bg-amber-500/30"
                                  : "bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                              }`}
                            >
                              {v.sync_state}
                            </button>
                          </td>
                          <td className="py-2 pr-3">
                            <select
                              disabled={!canManageOps || busyAction}
                              value={v.status}
                              onChange={(e) =>
                                handleVehicleStatusChange(v.id, e.target.value as VehicleStatus)
                              }
                              className="rounded border border-slate-700 bg-obsidian px-2 py-1 text-[11px] text-slate-200"
                            >
                              {["AVAILABLE", "ON_TRIP", "CHARGING", "MAINTENANCE"].map((st) => (
                                <option key={st} value={st}>
                                  {st}
                                </option>
                              ))}
                            </select>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* Drivers Table */}
          {crudSubTab === "DRIVERS" && (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="py-2 pr-3">Driver</th>
                    <th className="py-2 pr-3">Phone</th>
                    <th className="py-2 pr-3">Assigned EVs</th>
                    <th className="py-2 pr-3">Active Orders</th>
                    <th className="py-2 pr-3">Bot Bindings</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {drivers.map((drv) => (
                    <tr key={drv.id} className="hover:bg-obsidian/50">
                      <td className="py-2 pr-3">
                        <div className="font-semibold text-white flex items-center gap-1.5">
                          <Users className="w-3.5 h-3.5 text-cyan-400" />
                          <span>{drv.name}</span>
                        </div>
                        <div className="text-[11px] text-slate-400">{drv.email}</div>
                      </td>
                      <td className="py-2 pr-3 font-mono text-slate-300">
                        {drv.phone || "—"}
                      </td>
                      <td className="py-2 pr-3 font-mono text-emerald-300">
                        {drv.assigned_vehicle_regs.length > 0
                          ? drv.assigned_vehicle_regs.join(", ")
                          : "Pool"}
                      </td>
                      <td className="py-2 pr-3 font-mono text-slate-200">
                        {drv.active_deliveries_count}
                      </td>
                      <td className="py-2 pr-3 text-[11px] font-mono text-slate-400">
                        WA: {drv.whatsapp_jid ? "Linked" : "—"} · TG:{" "}
                        {drv.telegram_chat_id || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: QR CONTROL CENTER */}
      {mainTab === "QR" && (
        <div className="p-4 grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Left: Ed25519 Signed QR Generator & Printable Sheet */}
          <div className="lg:col-span-5 rounded-xl border border-slate-800 bg-obsidian p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Ed25519 Signed QR Generator
              </h4>
              <a
                href={api.printableQrSheetUrl()}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-xs text-cyan-300 hover:text-cyan-200"
              >
                <span>Open Printable Sheet</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
            </div>

            <div className="flex flex-wrap gap-2 text-xs">
              <select
                value={qrKind}
                onChange={(e) => setQrKind(e.target.value as "VEH" | "BAY")}
                className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
              >
                <option value="VEH">Vehicle Handover (VEH)</option>
                <option value="BAY">Charger Bay (BAY)</option>
              </select>

              {qrKind === "VEH" ? (
                <select
                  value={qrVehRef}
                  onChange={(e) => setQrVehRef(e.target.value)}
                  className="flex-1 rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
                >
                  {vehicles.map((v) => (
                    <option key={v.id} value={v.reg_number}>
                      {v.reg_number} ({v.model})
                    </option>
                  ))}
                </select>
              ) : (
                <>
                  <select
                    value={qrStationRef}
                    onChange={(e) => setQrStationRef(e.target.value)}
                    className="flex-1 rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
                  >
                    {stations.map((s) => (
                      <option key={s.id} value={String(s.id)}>
                        {s.name} ({s.charger_type})
                      </option>
                    ))}
                  </select>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={qrPort}
                    onChange={(e) => setQrPort(Number(e.target.value) || 1)}
                    className="w-16 rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
                    title="Port #"
                  />
                </>
              )}

              <button
                type="button"
                disabled={qrLoading}
                onClick={handleGenerateQr}
                className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 font-semibold text-white inline-flex items-center gap-1"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${qrLoading ? "animate-spin" : ""}`} />
                <span>Generate</span>
              </button>
            </div>

            {qrResult ? (
              <div className="rounded-lg border border-slate-800 bg-surface p-3 space-y-2.5 text-center">
                <img
                  src={qrResult.qr_data_uri}
                  alt={`QR ${qrResult.entity_id}`}
                  className="w-44 h-44 mx-auto rounded bg-white p-1.5"
                />
                <div className="text-[11px] text-emerald-300 font-mono">
                  {qrResult.entity_type} · {qrResult.entity_id}
                </div>
                <pre className="text-left text-[10px] font-mono text-slate-300 bg-obsidian p-2 rounded overflow-x-auto">
                  {qrResult.payload_json}
                </pre>
              </div>
            ) : (
              <div className="py-10 text-center text-xs text-slate-500 border border-dashed border-slate-800 rounded-lg">
                Select a vehicle or bay port and click Generate to preview signed QR.
              </div>
            )}
          </div>

          {/* Right: Live Scan & Offline-Sync Audit Log + Conflict Review */}
          <div className="lg:col-span-7 space-y-3">
            {conflictAlerts.length > 0 && (
              <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 space-y-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-amber-300">
                  <Bell className="w-4 h-4" />
                  <span>Active Alerts &amp; Offline Conflicts ({conflictAlerts.length})</span>
                </div>
                <div className="space-y-1.5 max-h-32 overflow-y-auto">
                  {conflictAlerts.map((al) => (
                    <div
                      key={al.id}
                      className="flex items-center justify-between gap-2 rounded bg-obsidian/80 px-2.5 py-1.5 text-xs"
                    >
                      <span className="text-slate-200">{al.message}</span>
                      {canManageOps && (
                        <button
                          type="button"
                          onClick={() => handleAckAlert(al.id)}
                          className="shrink-0 inline-flex items-center gap-1 rounded bg-emerald-600/80 hover:bg-emerald-500 px-2 py-1 text-[11px] font-semibold text-white"
                        >
                          <Check className="w-3 h-3" /> Review
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="rounded-xl border border-slate-800 bg-obsidian p-4">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-3">
                Live Scan &amp; Offline-Sync Audit Log ({syncEvents.length})
              </h4>
              {syncEvents.length === 0 ? (
                <p className="text-xs text-slate-500 py-6 text-center">
                  No QR scans or offline sync events recorded yet.
                </p>
              ) : (
                <div className="overflow-x-auto max-h-72">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-800 text-slate-400">
                      <tr>
                        <th className="py-2 pr-2">Event</th>
                        <th className="py-2 pr-2">Mode</th>
                        <th className="py-2 pr-2">Status</th>
                        <th className="py-2 pr-2">Entity</th>
                        <th className="py-2 pr-2">Device Time</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {syncEvents.map((ev) => (
                        <tr key={ev.id}>
                          <td className="py-2 pr-2 font-mono text-white">
                            {ev.event_type}
                            <div className="text-[10px] text-slate-500">
                              {ev.idempotency_key.slice(0, 8)}...
                            </div>
                          </td>
                          <td className="py-2 pr-2">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                ev.delivery_mode === "DELAYED_OFFLINE_SYNC"
                                  ? "bg-amber-500/20 text-amber-300"
                                  : "bg-emerald-500/15 text-emerald-300"
                              }`}
                            >
                              {ev.delivery_mode}
                            </span>
                          </td>
                          <td className="py-2 pr-2">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                ev.sync_status === "CONFLICT"
                                  ? "bg-rose-500/20 text-rose-300"
                                  : ev.sync_status === "DUPLICATE_IGNORED"
                                    ? "bg-slate-700 text-slate-300"
                                    : "bg-emerald-500/20 text-emerald-300"
                              }`}
                            >
                              {ev.sync_status}
                            </span>
                          </td>
                          <td className="py-2 pr-2 font-mono text-slate-300">
                            {ev.reg_number || ev.order_code || "—"}
                          </td>
                          <td className="py-2 pr-2 text-[11px] text-slate-400">
                            {new Date(ev.device_timestamp).toLocaleString()}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: BOT HUB */}
      {mainTab === "BOTS" && (
        <div className="p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              {(["ALL", "TELEGRAM", "WHATSAPP", "DASHBOARD"] as const).map((ch) => (
                <button
                  key={ch}
                  type="button"
                  onClick={() => setChannelFilter(ch)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    channelFilter === ch
                      ? "bg-panel text-white border border-slate-600"
                      : "bg-obsidian text-slate-400 border border-slate-800"
                  }`}
                >
                  {ch}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => setShowWaModal(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3.5 py-1.5 text-xs font-semibold text-white"
            >
              <QrCode className="w-4 h-4" />
              <span>Pair WhatsApp Baileys Worker</span>
            </button>
          </div>

          <WhatsAppContactBinder
            token={token}
            drivers={drivers}
            onBound={() => void onMutated()}
          />

          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-obsidian p-3">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Channel</th>
                  <th className="py-2 pr-3">Recipient</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Message</th>
                  <th className="py-2 pr-3">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {filteredNotifications.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-6 text-center text-slate-500">
                      No notifications logged for this channel yet.
                    </td>
                  </tr>
                ) : (
                  filteredNotifications.map((n) => (
                    <tr key={n.id}>
                      <td className="py-2 pr-3 font-mono font-semibold text-cyan-300">
                        {n.channel}
                      </td>
                      <td className="py-2 pr-3 font-mono text-slate-300">
                        {n.recipient || "—"}
                      </td>
                      <td className="py-2 pr-3">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            n.delivery_status === "SENT"
                              ? "bg-emerald-500/20 text-emerald-300"
                              : n.delivery_status === "FAILED"
                                ? "bg-rose-500/20 text-rose-300"
                                : "bg-amber-500/20 text-amber-300"
                          }`}
                        >
                          {n.delivery_status}
                        </span>
                      </td>
                      <td className="py-2 pr-3 text-slate-200">{n.message}</td>
                      <td className="py-2 pr-3 text-[11px] text-slate-400">
                        {new Date(n.timestamp).toLocaleString()}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <WhatsAppPairingModal open={showWaModal} onClose={() => setShowWaModal(false)} />
        </div>
      )}

      {/* TAB 4: ML CHARGE GUARD */}
      {mainTab === "ML" && (
        <MlChargeGuardTab
          token={token}
          userRole={userRole}
          vehicles={vehicles}
          deliveries={deliveries}
        />
      )}
    </section>
  );
};
