import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  BatteryCharging,
  Brain,
  CheckCircle2,
  Clock,
  Gauge,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { api } from "../../api/client";
import type {
  Delivery,
  MlChargeGuardEvaluation,
  MlModelStatus,
  MlRangePredictOut,
  MlRangeStatus,
  UserRole,
  Vehicle,
} from "../../api/types";

interface MlChargeGuardTabProps {
  token: string;
  userRole: UserRole;
  vehicles: Vehicle[];
  deliveries: Delivery[];
}

export const MlChargeGuardTab: React.FC<MlChargeGuardTabProps> = ({
  token,
  userRole,
  vehicles,
  deliveries,
}) => {
  const [status, setStatus] = useState<MlModelStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [retraining, setRetraining] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Interactive test simulator state
  const [selectedVehicleId, setSelectedVehicleId] = useState<number>(vehicles[0]?.id ?? 1);
  const [selectedDeliveryId, setSelectedDeliveryId] = useState<number>(deliveries[0]?.id ?? 1);
  const [socOverride, setSocOverride] = useState<string>("");
  const [predicting, setPredicting] = useState(false);
  const [prediction, setPrediction] = useState<MlChargeGuardEvaluation | null>(null);

  // EV Range Regressor (Trip_Telemetry_5000) state
  const [rangeStatus, setRangeStatus] = useState<MlRangeStatus | null>(null);
  const [rangeSoc, setRangeSoc] = useState<string>("28");
  const [rangeSpeed, setRangeSpeed] = useState<string>("45");
  const [rangeLoadKg, setRangeLoadKg] = useState<string>("320");
  const [rangeCapacityKwh, setRangeCapacityKwh] = useState<string>("30.2");
  const [rangeSohPct, setRangeSohPct] = useState<string>("92");
  const [rangeRoadType, setRangeRoadType] = useState<string>("Urban");
  const [rangeCarType, setRangeCarType] = useState<string>("Van");
  const [rangeTripKm, setRangeTripKm] = useState<string>("55");
  const [rangeLoading, setRangeLoading] = useState(false);
  const [rangeResult, setRangeResult] = useState<MlRangePredictOut | null>(null);

  const canTrain = userRole === "ADMIN" || userRole === "MANAGER";

  const loadStatus = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [res, rngRes] = await Promise.all([
        api.mlChargeGuardStatus(token),
        api.mlRangeStatus(token).catch(() => null),
      ]);
      setStatus(res);
      if (rngRes) setRangeStatus(rngRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load ML Charge Guard status.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    if (vehicles.length > 0 && !vehicles.some((v) => v.id === selectedVehicleId)) {
      setSelectedVehicleId(vehicles[0].id);
    }
  }, [vehicles, selectedVehicleId]);

  useEffect(() => {
    if (deliveries.length > 0 && !deliveries.some((d) => d.id === selectedDeliveryId)) {
      setSelectedDeliveryId(deliveries[0].id);
    }
  }, [deliveries, selectedDeliveryId]);

  const handleRetrain = async () => {
    if (!canTrain) return;
    setRetraining(true);
    setError(null);
    try {
      const res = await api.mlChargeGuardTrain(token, { samples: 4500, include_db: true });
      setStatus(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Model retraining failed.");
    } finally {
      setRetraining(false);
    }
  };

  const handlePredict = async (e: React.FormEvent) => {
    e.preventDefault();
    setPredicting(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {
        vehicle_id: selectedVehicleId,
        delivery_id: selectedDeliveryId,
      };
      const parsedSoc = Number(socOverride);
      if (socOverride.trim() !== "" && Number.isFinite(parsedSoc)) {
        body.current_soc_pct = Math.max(0, Math.min(100, parsedSoc));
      }
      const res = await api.mlChargeGuardPredict(token, body);
      setPrediction(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Prediction failed.");
    } finally {
      setPredicting(false);
    }
  };

  const handleRangePredict = async (e: React.FormEvent) => {
    e.preventDefault();
    setRangeLoading(true);
    setError(null);
    try {
      const soc = Math.max(0, Math.min(100, Number(rangeSoc) || 0));
      const res = await api.mlRangePredict(token, {
        battery_percentage: soc,
        speed_kmph: Math.max(5, Number(rangeSpeed) || 40),
        load_weight_kg: Math.max(0, Number(rangeLoadKg) || 120),
        battery_capacity_kwh: Math.max(5, Number(rangeCapacityKwh) || 30.2),
        battery_health_percent: Math.max(50, Math.min(100, Number(rangeSohPct) || 92)),
        road_type: rangeRoadType,
        car_type: rangeCarType,
        planned_trip_km: rangeTripKm.trim() === "" ? undefined : Math.max(0, Number(rangeTripKm) || 0),
      });
      setRangeResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Range prediction failed.");
    } finally {
      setRangeLoading(false);
    }
  };

  return (
    <div className="p-4 space-y-4">
      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading && !status ? (
        <div className="py-10 flex items-center justify-center gap-2 text-xs text-slate-400">
          <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
          <span>Loading trained ML Charge-Delay Guard metrics...</span>
        </div>
      ) : (
        status && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* Left: Model Telemetry, Metrics & Feature Importances */}
            <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-obsidian p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <Brain className="w-4 h-4 text-emerald-400" />
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-white">
                      {status.algorithm}
                    </h4>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5 font-mono">
                    {status.model_version} · {status.dataset.total_samples} samples ·{" "}
                    <span className="text-amber-300">{status.training_data_source}</span>
                  </div>
                </div>

                {canTrain && (
                  <button
                    type="button"
                    disabled={retraining}
                    onClick={handleRetrain}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${retraining ? "animate-spin" : ""}`} />
                    <span>{retraining ? "Training..." : "Retrain Model"}</span>
                  </button>
                )}
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-center font-mono">
                <div className="rounded-lg border border-slate-800 bg-surface p-2">
                  <div className="text-[10px] text-slate-400">Accuracy</div>
                  <div className="text-sm font-bold text-emerald-300">
                    {(status.metrics.accuracy * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-surface p-2">
                  <div className="text-[10px] text-slate-400">Precision</div>
                  <div className="text-sm font-bold text-cyan-300">
                    {(status.metrics.precision * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-surface p-2">
                  <div className="text-[10px] text-slate-400">Recall</div>
                  <div className="text-sm font-bold text-cyan-300">
                    {(status.metrics.recall * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-surface p-2">
                  <div className="text-[10px] text-slate-400">F1 Score</div>
                  <div className="text-sm font-bold text-emerald-300">
                    {(status.metrics.f1 * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-surface p-2">
                  <div className="text-[10px] text-slate-400">ROC-AUC</div>
                  <div className="text-sm font-bold text-indigo-300">
                    {status.metrics.roc_auc.toFixed(3)}
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-slate-300">
                  Top Learned Feature Importances
                </div>
                {status.feature_importances.slice(0, 6).map((fi) => (
                  <div key={fi.feature} className="space-y-0.5">
                    <div className="flex justify-between text-[11px] font-mono text-slate-400">
                      <span>{fi.feature}</span>
                      <span className="text-slate-200">{(fi.importance * 100).toFixed(1)}%</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                      <div
                        className="h-full bg-emerald-500 rounded-full"
                        style={{ width: `${Math.min(100, fi.importance * 100)}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>

              <p className="text-[11px] text-slate-400 border-t border-slate-800 pt-2">
                {status.estimation_note}
              </p>
            </div>

            {/* Right: Live Auto-Delay Request Simulator */}
            <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-obsidian p-4 space-y-3">
              <div className="flex items-center gap-2">
                <Clock className="w-4 h-4 text-amber-400" />
                <h4 className="text-xs font-semibold uppercase tracking-wider text-white">
                  Live Auto-Delay Evaluator (Pre-Dispatch Gate)
                </h4>
              </div>

              <form onSubmit={handlePredict} className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-xs">
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">EV Vehicle</label>
                  <select
                    value={selectedVehicleId}
                    onChange={(e) => setSelectedVehicleId(Number(e.target.value))}
                    className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
                  >
                    {vehicles.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.reg_number} ({v.current_soc_pct.toFixed(0)}%)
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Delivery Request</label>
                  <select
                    value={selectedDeliveryId}
                    onChange={(e) => setSelectedDeliveryId(Number(e.target.value))}
                    className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
                  >
                    {deliveries.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.order_code} ({d.distance_km}km, {d.payload_kg}kg)
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">
                    Test SoC % Override
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={0.5}
                    placeholder="Use live SoC"
                    value={socOverride}
                    onChange={(e) => setSocOverride(e.target.value)}
                    className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
                  />
                </div>

                <div className="sm:col-span-3 flex justify-end">
                  <button
                    type="submit"
                    disabled={predicting}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3.5 py-1.5 text-xs font-semibold text-white"
                  >
                    <BatteryCharging className="w-3.5 h-3.5" />
                    <span>{predicting ? "Scoring..." : "Evaluate Request Charge"}</span>
                  </button>
                </div>
              </form>

              {prediction && (
                <div
                  className={`rounded-xl border p-3.5 space-y-2 ${
                    prediction.should_delay
                      ? "border-amber-500/50 bg-amber-500/10"
                      : "border-emerald-500/40 bg-emerald-500/10"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {prediction.should_delay ? (
                        <AlertTriangle className="w-4 h-4 text-amber-300" />
                      ) : (
                        <CheckCircle2 className="w-4 h-4 text-emerald-300" />
                      )}
                      <span
                        className={`text-xs font-bold font-mono ${
                          prediction.should_delay ? "text-amber-200" : "text-emerald-200"
                        }`}
                      >
                        {prediction.decision}
                      </span>
                    </div>
                    <span className="text-[11px] font-mono text-slate-200">
                      Delay Risk: {(prediction.delay_probability * 100).toFixed(1)}% · Post-Trip{" "}
                      {prediction.projected_arrival_soc_pct.toFixed(1)}%
                    </span>
                  </div>

                  <p className="text-xs text-slate-200">{prediction.reason_text}</p>

                  {prediction.should_delay && (
                    <div className="text-[11px] font-mono text-amber-200">
                      Auto-defer by ~{prediction.recommended_delay_min} min (need +
                      {(prediction.required_charge_kwh ?? 0).toFixed(2)} kWh to{" "}
                      {(prediction.target_ready_soc_pct ?? 80).toFixed(0)}%)
                      {prediction.recommended_station
                        ? ` at ${prediction.recommended_station.station_name}`
                        : ""}
                    </div>
                  )}
                </div>
              )}

              {/* Recent Auto-Delay & Approval Audit Log */}
              <div className="pt-2 border-t border-slate-800 space-y-2">
                <div className="flex items-center justify-between text-[11px] text-slate-300 font-semibold">
                  <span>Recent Backend Enforcement Decisions ({status.recent_evaluations.length})</span>
                </div>
                {status.recent_evaluations.length === 0 ? (
                  <p className="text-xs text-slate-500">
                    No pre-dispatch ML evaluations recorded yet. Assign an EV to a delivery to trigger automatically.
                  </p>
                ) : (
                  <div className="max-h-40 overflow-y-auto space-y-1.5">
                    {status.recent_evaluations.map((ev) => (
                      <div
                        key={ev.id}
                        className="rounded border border-slate-800 bg-surface px-2.5 py-1.5 text-[11px] flex items-center justify-between gap-2"
                      >
                        <div className="truncate">
                          <span
                            className={`font-mono font-bold mr-1.5 ${
                              ev.should_delay ? "text-amber-300" : "text-emerald-300"
                            }`}
                          >
                            {ev.decision}
                          </span>
                          <span className="font-mono text-white">
                            {ev.order_code || `DEL-${ev.delivery_id}`} → {ev.reg_number || `EV-${ev.vehicle_id}`}
                          </span>
                          <span className="text-slate-400 ml-1.5">
                            ({(ev.delay_probability * 100).toFixed(0)}% risk)
                          </span>
                        </div>
                        <span className="text-[10px] font-mono text-slate-400 shrink-0">
                          {ev.trigger_source}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )
      )}

      {/* Bottom Section: EV Range Predictor Regressor (Trip_Telemetry_5000.csv) */}
      <div className="rounded-xl border border-slate-800 bg-obsidian p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <Gauge className="w-4 h-4 text-cyan-400" />
              <h4 className="text-xs font-semibold uppercase tracking-wider text-white">
                EV Range Predictor &amp; Trip Delay Check (RandomForestRegressor)
              </h4>
            </div>
            {rangeStatus ? (
              <div className="text-[11px] text-slate-400 mt-0.5 font-mono">
                {rangeStatus.model_version} · Held-out R²:{" "}
                <span className="text-emerald-300 font-semibold">
                  {(rangeStatus.metrics.r2 * 100).toFixed(1)}%
                </span>{" "}
                · MAE {rangeStatus.metrics.mae_km} km · {rangeStatus.sample_size.toLocaleString()} rows (
                <span className="text-amber-300">Modeled Estimate</span>)
              </div>
            ) : (
              <div className="text-[11px] text-slate-500 mt-0.5">
                Trained on merged Trip_Telemetry_5000.csv dataset
              </div>
            )}
          </div>
          <span className="rounded bg-cyan-500/15 border border-cyan-500/30 px-2 py-0.5 text-[10px] font-mono text-cyan-200">
            POST /ml/range-predict
          </span>
        </div>

        <form
          onSubmit={handleRangePredict}
          className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-9 gap-2.5 text-xs items-end"
        >
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">Battery %</label>
            <input
              type="number"
              min={0}
              max={100}
              step={1}
              value={rangeSoc}
              onChange={(e) => setRangeSoc(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">Speed (km/h)</label>
            <input
              type="number"
              min={5}
              max={180}
              value={rangeSpeed}
              onChange={(e) => setRangeSpeed(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">Load (kg)</label>
            <input
              type="number"
              min={0}
              max={5000}
              value={rangeLoadKg}
              onChange={(e) => setRangeLoadKg(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">Pack (kWh)</label>
            <input
              type="number"
              min={5}
              max={300}
              step={0.1}
              value={rangeCapacityKwh}
              onChange={(e) => setRangeCapacityKwh(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">SoH %</label>
            <input
              type="number"
              min={50}
              max={100}
              step={0.5}
              value={rangeSohPct}
              onChange={(e) => setRangeSohPct(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">Road Type</label>
            <select
              value={rangeRoadType}
              onChange={(e) => setRangeRoadType(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
            >
              <option value="Urban">Urban</option>
              <option value="Highway">Highway</option>
              <option value="Hill">Hill</option>
              <option value="Mixed">Mixed</option>
            </select>
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">EV Class</label>
            <select
              value={rangeCarType}
              onChange={(e) => setRangeCarType(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100"
            >
              <option value="Van">Van</option>
              <option value="Sedan">Sedan</option>
              <option value="Hatchback">Hatchback</option>
              <option value="SUV">SUV</option>
            </select>
          </div>
          <div>
            <label className="block text-[10px] text-slate-400 mb-1">Trip km</label>
            <input
              type="number"
              min={0}
              max={1000}
              step={1}
              value={rangeTripKm}
              onChange={(e) => setRangeTripKm(e.target.value)}
              className="w-full rounded border border-slate-700 bg-surface px-2 py-1.5 text-slate-100 font-mono"
            />
          </div>
          <button
            type="submit"
            disabled={rangeLoading}
            className="rounded-lg bg-cyan-600 hover:bg-cyan-500 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60 h-[34px]"
          >
            {rangeLoading ? "Predicting..." : "Predict Range"}
          </button>
        </form>

        {rangeResult && (
          <div
            className={`rounded-xl border p-3 text-xs flex flex-wrap items-center justify-between gap-3 ${
              rangeResult.should_delay
                ? "border-amber-500/40 bg-amber-500/10"
                : "border-emerald-500/40 bg-emerald-500/10"
            }`}
          >
            <div className="space-y-0.5">
              <div className="flex items-center gap-2 font-mono">
                <span className="text-base font-bold text-white">
                  {rangeResult.predicted_range_km} km
                </span>
                <span className="text-[11px] text-slate-300">
                  (CI: {rangeResult.confidence_interval.low_km}–
                  {rangeResult.confidence_interval.high_km} km)
                </span>
                <span className="rounded bg-obsidian px-2 py-0.5 text-[10px] font-semibold text-cyan-300 border border-slate-700">
                  {rangeResult.battery_status}
                </span>
                <span
                  className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                    rangeResult.should_delay
                      ? "bg-amber-500/25 text-amber-200"
                      : "bg-emerald-500/25 text-emerald-200"
                  }`}
                >
                  {rangeResult.should_delay ? "AUTO-DELAY TRIP" : "RANGE APPROVED"}
                </span>
              </div>
              <div className="text-slate-200">{rangeResult.reason_text}</div>
            </div>
            <span className="text-[10px] font-mono text-slate-400">
              Modeled estimate · not sensor telemetry
            </span>
          </div>
        )}
      </div>
    </div>
  );
};
