import { useEffect } from "react";
import { Loader2 } from "lucide-react";
import { MlChargeGuardTab } from "@/components/Console/MlChargeGuardTab";
import { useFleetData } from "@/hooks/useFleetData";
import { ensureBackendManagerJwt } from "@/services/backendSync";
import { useAuthStore } from "@/store/authStore";

export default function ManagerMlGuardPage() {
  const { backendToken, backendUser } = useAuthStore();

  useEffect(() => {
    void ensureBackendManagerJwt();
  }, []);

  const { data, loading } = useFleetData(backendToken, () => {
    void ensureBackendManagerJwt();
  });

  return (
    <div className="page fade-up">
      <div className="topbar">
        <div className="topbar-title">🛡️ ML Auto Charge-Delay Guard &amp; Range Predictor</div>
        <div className="topbar-right">
          <span className="badge badge-primary">scikit-learn + Trip_Telemetry_5000</span>
        </div>
      </div>

      <div style={{ padding: "1.8rem" }}>
        {!backendToken || (loading && !data.vehicles.length) ? (
          <div className="card" style={{ textAlign: "center", padding: "3rem" }}>
            <Loader2 className="w-7 h-7 animate-spin text-[#00D4AA] mx-auto mb-2" />
            <p style={{ color: "var(--muted)", fontSize: ".88rem" }}>Loading ML models...</p>
          </div>
        ) : (
          <MlChargeGuardTab
            token={backendToken}
            userRole={backendUser?.role ?? "MANAGER"}
            vehicles={data.vehicles}
            deliveries={data.deliveries}
          />
        )}
      </div>
    </div>
  );
}
