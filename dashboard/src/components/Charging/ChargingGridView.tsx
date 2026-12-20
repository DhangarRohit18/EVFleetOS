import React, { useMemo } from "react";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { BatteryCharging, Zap } from "lucide-react";
import type { ChargerLoadSlot, ChargingSessionItem } from "../../api/types";

interface ChargingGridViewProps {
  sessions: ChargingSessionItem[];
  timeline: ChargerLoadSlot[];
}

const STRATEGY_COLOR: Record<string, string> = {
  OFF_PEAK_AC: "#10b981",
  CHARGE_LATE: "#6366f1",
  PARTIAL_DC_TOPUP: "#f59e0b",
};

interface GanttRow {
  label: string;
  offsetHours: number;
  durationHours: number;
  strategy: string;
  regNumber: string;
  startSoc: number;
  targetSoc: number;
  plannedKwh: number;
  estimatedKw: number;
  estimatedCostInr: number;
  startLabel: string;
  endLabel: string;
  status: string;
}

export const ChargingGridView: React.FC<ChargingGridViewProps> = ({
  sessions,
  timeline,
}) => {
  const ganttData: GanttRow[] = useMemo(() => {
    if (sessions.length === 0) return [];
    const minTs = Math.min(...sessions.map((s) => new Date(s.start_time).getTime()));
    return sessions.map((s) => {
      const startMs = new Date(s.start_time).getTime();
      const endMs = new Date(s.end_time).getTime();
      const offsetHours = Math.max(0, (startMs - minTs) / 3_600_000);
      const durationHours = Math.max(0.25, (endMs - startMs) / 3_600_000);
      return {
        label: `${s.station_name.split(" ")[0]} P${s.port_no} (${s.reg_number.slice(-4)})`,
        offsetHours: Number(offsetHours.toFixed(2)),
        durationHours: Number(durationHours.toFixed(2)),
        strategy: s.charging_strategy,
        regNumber: s.reg_number,
        startSoc: s.start_soc_pct,
        targetSoc: s.target_soc_pct,
        plannedKwh: s.planned_kwh,
        estimatedKw: s.estimated_kw,
        estimatedCostInr: s.estimated_cost_inr,
        startLabel: new Date(s.start_time).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
        }),
        endLabel: new Date(s.end_time).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
        }),
        status: s.status,
      };
    });
  }, [sessions]);

  const siteGridCap = useMemo(() => {
    if (timeline.length === 0) return 0;
    return Math.max(...timeline.map((t) => t.site_grid_cap_kw || 0));
  }, [timeline]);

  return (
    <section className="grid grid-cols-1 xl:grid-cols-2 gap-4">
      {/* Horizontal Charging Gantt by Charger Port */}
      <div className="rounded-xl border border-slate-800 bg-surface p-4 flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2">
            <BatteryCharging className="w-4 h-4 text-emerald-400" />
            <h3 className="text-sm font-semibold text-white">
              Charging Schedule Gantt by Charger Port
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-2.5 text-[11px] text-slate-300">
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded bg-emerald-500 inline-block" /> Off-Peak AC
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded bg-indigo-500 inline-block" /> Charge-Late
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded bg-amber-500 inline-block" /> Partial DC Top-Up
            </span>
          </div>
        </div>

        {ganttData.length === 0 ? (
          <div className="h-64 flex items-center justify-center rounded-lg border border-dashed border-slate-800 text-xs text-slate-400">
            No active or scheduled charging sessions found in database.
          </div>
        ) : (
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={ganttData}
                layout="vertical"
                margin={{ top: 8, right: 20, left: 20, bottom: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" horizontal={false} />
                <XAxis
                  type="number"
                  stroke="#94a3b8"
                  fontSize={11}
                  unit="h"
                  domain={[0, "dataMax + 1"]}
                />
                <YAxis
                  type="category"
                  dataKey="label"
                  width={135}
                  stroke="#cbd5e1"
                  fontSize={11}
                />
                <Tooltip
                  cursor={{ fill: "rgba(148, 163, 184, 0.08)" }}
                  content={({ active, payload }) => {
                    if (!active || !payload?.length) return null;
                    const row = payload[0].payload as GanttRow;
                    return (
                      <div className="rounded-lg border border-slate-700 bg-obsidian p-2.5 text-xs shadow-xl space-y-1">
                        <div className="font-bold text-white font-mono">
                          {row.regNumber} · {row.strategy}
                        </div>
                        <div className="text-slate-300">
                          Window: {row.startLabel} → {row.endLabel} ({row.status})
                        </div>
                        <div className="text-emerald-300 font-mono">
                          SoC: {row.startSoc}% → {row.targetSoc}% · {row.plannedKwh} kWh @{" "}
                          {row.estimatedKw} kW
                        </div>
                        <div className="text-slate-400">
                          Est. Cost: ₹{row.estimatedCostInr.toFixed(2)} (Model Estimate)
                        </div>
                      </div>
                    );
                  }}
                />
                <Bar dataKey="offsetHours" stackId="gantt" fill="transparent" isAnimationActive={false} />
                <Bar dataKey="durationHours" stackId="gantt" radius={[4, 4, 4, 4]}>
                  {ganttData.map((entry, idx) => (
                    <Cell
                      key={`cell-${idx}`}
                      fill={STRATEGY_COLOR[entry.strategy] || "#38bdf8"}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      {/* 24h Power Load Curve vs Baseline Peak & site_grid_cap_kw */}
      <div className="rounded-xl border border-slate-800 bg-surface p-4 flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2">
            <Zap className="w-4 h-4 text-cyan-400" />
            <h3 className="text-sm font-semibold text-white">
              Grid Load Curve vs. Site Grid Ceiling
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-300">
            <span className="inline-flex items-center gap-1">
              <span className="w-3 h-0.5 bg-emerald-400 inline-block" /> Optimized (kW)
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-3 h-0.5 bg-rose-400 inline-block" /> Baseline Peak
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-3 h-0.5 bg-cyan-400 inline-block" /> Grid Cap ({siteGridCap} kW)
            </span>
          </div>
        </div>

        {timeline.length === 0 ? (
          <div className="h-64 flex items-center justify-center rounded-lg border border-dashed border-slate-800 text-xs text-slate-400">
            No load timeline data available yet.
          </div>
        ) : (
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart
                data={timeline}
                margin={{ top: 10, right: 16, left: 0, bottom: 8 }}
              >
                <defs>
                  <linearGradient id="optKwGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10b981" stopOpacity={0.45} />
                    <stop offset="95%" stopColor="#10b981" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis
                  dataKey="slot_label"
                  stroke="#94a3b8"
                  fontSize={10}
                  interval={3}
                />
                <YAxis stroke="#94a3b8" fontSize={11} unit=" kW" />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0b1118",
                    borderColor: "#334155",
                    borderRadius: "8px",
                    fontSize: "12px",
                  }}
                />
                {siteGridCap > 0 && (
                  <ReferenceLine
                    y={siteGridCap}
                    stroke="#06b6d4"
                    strokeDasharray="6 4"
                    label={{
                      value: `Grid Cap ${siteGridCap} kW`,
                      fill: "#22d3ee",
                      fontSize: 10,
                      position: "insideTopRight",
                    }}
                  />
                )}
                <Area
                  type="monotone"
                  dataKey="total_kw"
                  name="Optimized Load (kW)"
                  stroke="#10b981"
                  strokeWidth={2}
                  fill="url(#optKwGrad)"
                />
                <Line
                  type="monotone"
                  dataKey="baseline_peak_kw"
                  name="Baseline Peak (kW)"
                  stroke="#ef4444"
                  strokeWidth={1.8}
                  strokeDasharray="4 4"
                  dot={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </section>
  );
};
