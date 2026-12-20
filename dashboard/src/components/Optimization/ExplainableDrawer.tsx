import React, { useState } from "react";
import { ChevronDown, ChevronRight, Cpu, Info } from "lucide-react";
import type { Assignment } from "../../api/types";

interface ExplainableDrawerProps {
  assignments: Assignment[];
  selectedDeliveryId: number | null;
  onSelectDelivery: (deliveryId: number) => void;
}

export const ExplainableDrawer: React.FC<ExplainableDrawerProps> = ({
  assignments,
  selectedDeliveryId,
  onSelectDelivery,
}) => {
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({});

  const toggleExpand = (deliveryId: number) => {
    setExpandedIds((prev) => ({ ...prev, [deliveryId]: !prev[deliveryId] }));
  };

  return (
    <div className="rounded-xl border border-slate-800 bg-surface flex flex-col h-[500px]">
      <div className="px-4 py-2.5 border-b border-slate-800 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Cpu className="w-4 h-4 text-emerald-400" />
          <h3 className="text-sm font-semibold text-white">
            Explainable Optimization Drawer
          </h3>
        </div>
        <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] font-mono text-slate-300">
          {assignments.length} assigned
        </span>
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-2.5">
        {assignments.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center px-6 text-xs text-slate-400 space-y-2">
            <Info className="w-6 h-6 text-slate-500" />
            <p>
              No explainable optimization assignments persisted yet. Run{" "}
              <strong className="text-slate-200">Run Optimizer</strong> above to generate
              route assignments and per-vehicle rejection reasons.
            </p>
          </div>
        ) : (
          assignments.map((item) => {
            const isSelected = item.delivery_id === selectedDeliveryId;
            const isExpanded = Boolean(expandedIds[item.delivery_id]);
            return (
              <div
                key={`${item.delivery_id}-${item.vehicle_id}`}
                onClick={() => onSelectDelivery(item.delivery_id)}
                className={`rounded-lg border p-3 cursor-pointer transition ${
                  isSelected
                    ? "border-emerald-500 bg-emerald-500/10"
                    : "border-slate-800 bg-obsidian/70 hover:border-slate-700"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold text-white font-mono">
                      {item.order_code}
                    </span>
                    <span className="text-xs text-slate-400">→</span>
                    <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[11px] font-semibold font-mono text-emerald-300">
                      {item.reg_number}
                    </span>
                    {item.driver_name && (
                      <span className="text-[11px] text-slate-400">
                        ({item.driver_name})
                      </span>
                    )}
                  </div>
                  <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300">
                    Est.
                  </span>
                </div>

                <div className="mt-2 grid grid-cols-4 gap-1.5 text-[11px] font-mono">
                  <div className="rounded bg-surface px-2 py-1">
                    <span className="text-slate-500 block text-[10px]">Energy</span>
                    <span className="text-slate-200">{item.estimated_kwh.toFixed(2)} kWh</span>
                  </div>
                  <div className="rounded bg-surface px-2 py-1">
                    <span className="text-slate-500 block text-[10px]">Arr SoC</span>
                    <span
                      className={
                        item.projected_arrival_soc_pct < 20
                          ? "text-rose-400"
                          : item.projected_arrival_soc_pct < 40
                            ? "text-amber-300"
                            : "text-emerald-300"
                      }
                    >
                      {item.projected_arrival_soc_pct.toFixed(1)}%
                    </span>
                  </div>
                  <div className="rounded bg-surface px-2 py-1">
                    <span className="text-slate-500 block text-[10px]">Cost</span>
                    <span className="text-slate-200">₹{item.estimated_cost_inr.toFixed(1)}</span>
                  </div>
                  <div className="rounded bg-surface px-2 py-1">
                    <span className="text-slate-500 block text-[10px]">Wear</span>
                    <span className="text-cyan-300">{item.degradation_score.toFixed(2)}</span>
                  </div>
                </div>

                <p className="mt-2 text-xs text-slate-300 leading-relaxed">
                  {item.reason_text}
                </p>

                {item.rejected_alternatives_json.length > 0 && (
                  <div className="mt-2 pt-2 border-t border-slate-800/80">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleExpand(item.delivery_id);
                      }}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-cyan-300 hover:text-cyan-200"
                    >
                      {isExpanded ? (
                        <ChevronDown className="w-3.5 h-3.5" />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5" />
                      )}
                      <span>
                        Why {item.rejected_alternatives_json.length} other EVs were rejected
                      </span>
                    </button>

                    {isExpanded && (
                      <div className="mt-2 space-y-1.5 max-h-40 overflow-y-auto pr-1">
                        {item.rejected_alternatives_json.map((rej) => (
                          <div
                            key={`${item.delivery_id}-rej-${rej.vehicle_id}`}
                            className="rounded border border-slate-800 bg-surface/90 px-2.5 py-1.5 text-[11px]"
                          >
                            <div className="flex items-center justify-between font-mono">
                              <span className="text-slate-200 font-semibold">
                                {rej.reg_number}
                              </span>
                              <span className="text-slate-400">
                                Max {rej.max_payload_kg} kg
                                {rej.projected_soc_pct != null
                                  ? ` · Proj ${rej.projected_soc_pct}%`
                                  : ""}
                              </span>
                            </div>
                            <p className="text-rose-300/90 mt-0.5">{rej.rejection_reason}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
