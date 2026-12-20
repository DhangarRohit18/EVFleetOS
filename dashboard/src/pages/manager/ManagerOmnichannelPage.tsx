import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { OperationsConsole } from "@/components/Console/OperationsConsole";
import { useFleetData } from "@/hooks/useFleetData";
import { ensureBackendManagerJwt } from "@/services/backendSync";
import { useAuthStore } from "@/store/authStore";

export default function ManagerOmnichannelPage() {
  const { backendToken, backendUser } = useAuthStore();
  const [subView, setSubView] = useState<"BOTS" | "QR" | "CRUD">("BOTS");

  useEffect(() => {
    void ensureBackendManagerJwt();
  }, []);

  const { data, loading, refresh } = useFleetData(backendToken, () => {
    void ensureBackendManagerJwt();
  });

  return (
    <div className="page fade-up">
      <div className="topbar">
        <div className="topbar-title">📱 Signed QR, Offline Sync, Extension &amp; WhatsApp Bots</div>
        <div className="topbar-right">
          {(["BOTS", "QR", "CRUD"] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => setSubView(tab)}
              className={`btn btn-sm ${subView === tab ? "btn-primary" : "btn-ghost"}`}
            >
              {tab === "BOTS" ? "WhatsApp & Bots" : tab === "QR" ? "QR & Offline Sync" : "Extension & Orders"}
            </button>
          ))}
        </div>
      </div>

      <div style={{ padding: "1.8rem" }}>
        {!backendToken || (loading && !data.vehicles.length) ? (
          <div className="card" style={{ textAlign: "center", padding: "3rem" }}>
            <Loader2 className="w-7 h-7 animate-spin text-[#00D4AA] mx-auto mb-2" />
            <p style={{ color: "var(--muted)", fontSize: ".88rem" }}>Connecting to Omnichannel APIs...</p>
          </div>
        ) : (
          <OperationsConsole
            token={backendToken}
            userRole={backendUser?.role ?? "MANAGER"}
            vehicles={data.vehicles}
            deliveries={data.deliveries}
            drivers={data.drivers}
            stations={data.stations}
            syncEvents={data.syncEvents}
            activeAlerts={data.summary?.active_alerts ?? []}
            notifications={data.notifications}
            forcedMainTab={subView}
            onMutated={async () => {
              await refresh(false);
            }}
          />
        )}
      </div>
    </div>
  );
}
