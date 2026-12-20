import { useEffect, useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { ChargingGridView } from "@/components/Charging/ChargingGridView";
import { FleetMap } from "@/components/Map/FleetMap";
import { ExplainableDrawer } from "@/components/Optimization/ExplainableDrawer";
import { DisruptionBar } from "@/components/WhatIf/DisruptionBar";
import { useFleetData } from "@/hooks/useFleetData";
import { ensureBackendManagerJwt } from "@/services/backendSync";
import { useAuthStore } from "@/store/authStore";

export default function ManagerDispatchPage() {
  const { backendToken, backendUser } = useAuthStore();
  const [selectedDeliveryId, setSelectedDeliveryId] = useState<number | null>(null);

  useEffect(() => {
    void ensureBackendManagerJwt();
  }, []);

  const { data, loading, refreshing, transport, refresh } = useFleetData(backendToken, () => {
    void ensureBackendManagerJwt();
  });

  const opt = data.summary?.latest_optimization ?? null;

  return (
    <div className="page fade-up">
      <div className="topbar">
        <div className="topbar-title">⚡ Live Optimizer, Map &amp; Grid Schedule</div>
        <div className="topbar-right">
          <span className="badge badge-primary">{transport}</span>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            disabled={refreshing}
            onClick={() => void refresh(false)}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <div style={{ padding: "1.8rem" }} className="space-y-5">
        {!backendToken || (loading && !data.summary) ? (
          <div className="card" style={{ textAlign: "center", padding: "3rem" }}>
            <Loader2 className="w-7 h-7 animate-spin text-[#00D4AA] mx-auto mb-2" />
            <p style={{ color: "var(--muted)", fontSize: ".88rem" }}>
              Connecting to EV FleetOS OR-Tools Backend...
            </p>
          </div>
        ) : (
          <>
            {opt && (
              <div className="kpi-grid">
                <div className="kpi-card">
                  <div className="kpi-icon" style={{ background: "rgba(0,212,170,.15)" }}>⚡</div>
                  <div>
                    <div className="kpi-val">{opt.delta.energy_saved_kwh.toFixed(1)} kWh</div>
                    <div className="kpi-lbl">Est. Energy Saved vs Baseline</div>
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-icon" style={{ background: "rgba(34,197,94,.15)" }}>₹</div>
                  <div>
                    <div className="kpi-val">₹{opt.delta.cost_saved_inr.toFixed(0)}</div>
                    <div className="kpi-lbl">Est. Cost Saved (ToU)</div>
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-icon" style={{ background: "rgba(59,130,246,.15)" }}>📉</div>
                  <div>
                    <div className="kpi-val">{opt.delta.peak_kw_reduced.toFixed(1)} kW</div>
                    <div className="kpi-lbl">Peak Grid Shaved</div>
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-icon" style={{ background: "rgba(245,158,11,.15)" }}>🔋</div>
                  <div>
                    <div className="kpi-val">{opt.delta.degradation_score_reduced.toFixed(1)}</div>
                    <div className="kpi-lbl">Degradation Score Avoided</div>
                  </div>
                </div>
              </div>
            )}

            <DisruptionBar
              token={backendToken}
              userRole={backendUser?.role ?? "MANAGER"}
              stations={data.stations}
              deliveries={data.deliveries}
              currentOptimization={opt}
              onOptimized={async () => {
                await refresh(false);
              }}
            />

            <section className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              <div className="lg:col-span-7">
                <FleetMap
                  token={backendToken}
                  vehicles={data.vehicles}
                  stations={data.stations}
                  deliveries={data.deliveries}
                  routeMatrix={data.routeMatrix}
                  selectedDeliveryId={selectedDeliveryId}
                  onSelectDelivery={(delId) => setSelectedDeliveryId(delId)}
                />
              </div>
              <div className="lg:col-span-5">
                <ExplainableDrawer
                  assignments={data.summary?.latest_assignments ?? []}
                  selectedDeliveryId={selectedDeliveryId}
                  onSelectDelivery={(delId) => setSelectedDeliveryId(delId)}
                />
              </div>
            </section>

            <ChargingGridView
              sessions={data.chargingSessions}
              timeline={data.summary?.charger_load_timeline ?? []}
            />
          </>
        )}
      </div>
    </div>
  );
}
