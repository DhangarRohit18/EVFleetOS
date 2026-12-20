import React, { useState } from "react";
import { AlertTriangle, Flame, Play, PlusCircle, PowerOff, Zap } from "lucide-react";
import { api } from "../../api/client";
import type {
  ChargingStation,
  Delivery,
  OptimizationRun,
  OptimizeResponse,
  UserRole,
} from "../../api/types";

interface DisruptionBarProps {
  token: string;
  userRole: UserRole;
  stations: ChargingStation[];
  deliveries: Delivery[];
  currentOptimization: OptimizationRun | null;
  onOptimized: (res: OptimizeResponse) => Promise<void>;
}

export const DisruptionBar: React.FC<DisruptionBarProps> = ({
  token,
  userRole,
  stations,
  deliveries,
  currentOptimization,
  onOptimized,
}) => {
  const [disabledStationIds, setDisabledStationIds] = useState<number[]>([]);
  const [doublePeakTariff, setDoublePeakTariff] = useState(false);
  const [urgentDeliveryIds, setUrgentDeliveryIds] = useState<number[]>([]);
  const [showInjectForm, setShowInjectForm] = useState(false);
  const [injectOrderCode, setInjectOrderCode] = useState("");
  const [injectPayloadKg, setInjectPayloadKg] = useState("420");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [beforeAfter, setBeforeAfter] = useState<{
    before: OptimizationRun | null;
    after: OptimizationRun;
    solverBackend: string;
  } | null>(null);

  const canOptimize = userRole === "ADMIN" || userRole === "MANAGER" || userRole === "OPERATOR";
  const pendingDeliveries = deliveries.filter(
    (d) => d.status === "PENDING" || d.status === "ASSIGNED"
  );

  const toggleStation = (id: number) => {
    setDisabledStationIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const toggleUrgent = (id: number) => {
    setUrgentDeliveryIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleRunOptimizer = async () => {
    if (!canOptimize) return;
    setRunning(true);
    setError(null);
    const prevRun = currentOptimization;
    try {
      const res = await api.optimize(token, {
        disabled_station_ids: disabledStationIds,
        peak_tariff_multiplier: doublePeakTariff ? 2.0 : 1.0,
        urgent_delivery_ids: urgentDeliveryIds,
      });
      setBeforeAfter({
        before: prevRun,
        after: res.optimization_run,
        solverBackend: res.solver_backend,
      });
      await onOptimized(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Optimization failed.");
    } finally {
      setRunning(false);
    }
  };

  const handleInjectUrgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canOptimize) return;
    setRunning(true);
    setError(null);
    const prevRun = currentOptimization;
    try {
      const now = new Date();
      const winStart = new Date(now.getTime() + 15 * 60_000);
      const winEnd = new Date(now.getTime() + 70 * 60_000);
      const code =
        injectOrderCode.trim() || `ORD-URG-${Math.floor(1000 + Math.random() * 9000)}`;
      const created = await api.createDelivery(token, {
        order_code: code,
        pickup_address: "Koramangala Depot",
        pickup_lat: 12.9352,
        pickup_lng: 77.6245,
        drop_address: "Whitefield ITPL Express Drop",
        drop_lat: 12.9698,
        drop_lng: 77.75,
        distance_km: 17.5,
        est_duration_min: 40,
        elevation_gain_m: 85,
        payload_kg: Number(injectPayloadKg) || 420,
        window_start: winStart.toISOString(),
        window_end: winEnd.toISOString(),
        priority: "URGENT",
        source_channel: "DASHBOARD",
      });

      const nextUrgents = [...urgentDeliveryIds, created.id];
      setUrgentDeliveryIds(nextUrgents);
      setShowInjectForm(false);
      setInjectOrderCode("");

      const res = await api.optimize(token, {
        disabled_station_ids: disabledStationIds,
        peak_tariff_multiplier: doublePeakTariff ? 2.0 : 1.0,
        urgent_delivery_ids: nextUrgents,
      });
      setBeforeAfter({
        before: prevRun,
        after: res.optimization_run,
        solverBackend: res.solver_backend,
      });
      await onOptimized(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to inject urgent delivery.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <section className="rounded-xl border border-slate-800 bg-surface p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Flame className="w-4 h-4 text-amber-400" />
          <h2 className="text-sm font-semibold text-white">
            &ldquo;What-If&rdquo; Disruption Simulator
          </h2>
          {!canOptimize && (
            <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-400">
              Read-only for {userRole}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* 2x Peak Tariff Toggle */}
          <button
            type="button"
            disabled={!canOptimize}
            onClick={() => setDoublePeakTariff((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
              doublePeakTariff
                ? "border-amber-500 bg-amber-500/20 text-amber-300"
                : "border-slate-700 bg-obsidian text-slate-300 hover:border-slate-600"
            }`}
          >
            <Zap className="w-3.5 h-3.5" />
            <span>2x Peak Tariff {doublePeakTariff ? "(ON)" : "(1x)"}</span>
          </button>

          {/* Inject Urgent Delivery Button */}
          <button
            type="button"
            disabled={!canOptimize}
            onClick={() => setShowInjectForm((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-obsidian px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-cyan-500/50 transition"
          >
            <PlusCircle className="w-3.5 h-3.5 text-cyan-400" />
            <span>Inject Urgent Delivery</span>
          </button>

          {/* Run Optimizer CTA */}
          <button
            type="button"
            disabled={!canOptimize || running}
            onClick={handleRunOptimizer}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-4 py-1.5 text-xs font-semibold text-white shadow transition"
          >
            <Play className="w-3.5 h-3.5" />
            <span>{running ? "Optimizing..." : "Run Optimizer"}</span>
          </button>
        </div>
      </div>

      {/* Station Outage Toggles + Escalate Pending Order */}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="text-slate-400 font-medium inline-flex items-center gap-1">
          <PowerOff className="w-3.5 h-3.5 text-rose-400" /> Disable Charger Station:
        </span>
        {stations.map((stn) => {
          const disabled = disabledStationIds.includes(stn.id);
          return (
            <button
              key={stn.id}
              type="button"
              disabled={!canOptimize}
              onClick={() => toggleStation(stn.id)}
              className={`rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                disabled
                  ? "border-rose-500 bg-rose-500/20 text-rose-300 line-through"
                  : "border-slate-700 bg-obsidian text-slate-300 hover:border-slate-500"
              }`}
            >
              {stn.name} ({stn.charger_type})
            </button>
          );
        })}

        {pendingDeliveries.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 ml-auto">
            <span className="text-slate-400">Escalate Urgent:</span>
            {pendingDeliveries.slice(0, 4).map((d) => {
              const marked = urgentDeliveryIds.includes(d.id);
              return (
                <button
                  key={d.id}
                  type="button"
                  disabled={!canOptimize}
                  onClick={() => toggleUrgent(d.id)}
                  className={`rounded border px-2 py-0.5 text-[11px] font-mono transition ${
                    marked
                      ? "border-amber-500 bg-amber-500/20 text-amber-300"
                      : "border-slate-700 bg-obsidian text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {d.order_code}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Quick Inject Urgent Delivery Form */}
      {showInjectForm && (
        <form
          onSubmit={handleInjectUrgent}
          className="rounded-lg border border-cyan-500/30 bg-obsidian/90 p-3 flex flex-wrap items-end gap-3 text-xs"
        >
          <div>
            <label className="block text-slate-400 mb-1">Order Code (optional)</label>
            <input
              type="text"
              value={injectOrderCode}
              onChange={(e) => setInjectOrderCode(e.target.value)}
              placeholder="Auto-generated if empty"
              className="rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Payload (kg)</label>
            <input
              type="number"
              min="10"
              max="2600"
              value={injectPayloadKg}
              onChange={(e) => setInjectPayloadKg(e.target.value)}
              className="w-28 rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <button
            type="submit"
            disabled={running}
            className="rounded-lg bg-cyan-600 hover:bg-cyan-500 px-3 py-1.5 font-semibold text-white"
          >
            Create Urgent Order &amp; Re-Optimize
          </button>
        </form>
      )}

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Before vs After Delta Banner */}
      {beforeAfter && (
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs flex flex-wrap items-center justify-between gap-2">
          <div className="text-emerald-200">
            <strong>Solver ({beforeAfter.solverBackend})</strong> completed Run #
            {beforeAfter.after.id}: Optimized Cost{" "}
            <span className="font-mono font-bold">
              ₹{beforeAfter.after.optimized.cost_inr.toFixed(2)}
            </span>{" "}
            (vs Baseline ₹{beforeAfter.after.baseline.cost_inr.toFixed(2)}) · Peak{" "}
            <span className="font-mono font-bold">
              {beforeAfter.after.optimized.peak_kw.toFixed(1)} kW
            </span>
          </div>
          {beforeAfter.before && (
            <div className="text-slate-300 font-mono text-[11px]">
              Previous Run #{beforeAfter.before.id}: ₹
              {beforeAfter.before.optimized.cost_inr.toFixed(2)} → Current: ₹
              {beforeAfter.after.optimized.cost_inr.toFixed(2)} (
              {(
                beforeAfter.after.optimized.cost_inr - beforeAfter.before.optimized.cost_inr
              ).toFixed(2)}{" "}
              INR Δ)
            </div>
          )}
        </div>
      )}
    </section>
  );
};
