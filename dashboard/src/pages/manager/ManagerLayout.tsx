import { useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { WhatsAppPairingModal } from "@/components/Console/WhatsAppPairingModal";
import { JuryDemoHubModal } from "@/components/Layout/JuryDemoHubModal";
import { ensureBackendManagerJwt } from "@/services/backendSync";
import { useAuthStore } from "@/store/authStore";

const NAV = [
  { to: "dashboard", icon: "📊", label: "Dashboard" },
  { to: "fleet", icon: "🚗", label: "Fleet Overview" },
  { to: "drivers", icon: "👥", label: "My Drivers" },
  { to: "battery", icon: "🔋", label: "Battery Health" },
  { to: "behavior", icon: "🧠", label: "Behaviour" },
  { to: "cost", icon: "💰", label: "Cost Analysis" },
  { to: "reports", icon: "📄", label: "Reports" },
];

const ENGINE_NAV = [
  { to: "dispatch", icon: "⚡", label: "Optimizer & Map" },
  { to: "ml-guard", icon: "🛡️", label: "ML Charge Guard" },
  { to: "operations", icon: "📱", label: "QR, Sync & Bots" },
];

export default function ManagerLayout() {
  const { user, backendToken, logout } = useAuthStore();
  const navigate = useNavigate();
  const [waStatus, setWaStatus] = useState<string>("CHECKING");
  const [showWaModal, setShowWaModal] = useState(false);
  const [showJuryModal, setShowJuryModal] = useState(false);

  useEffect(() => {
    void ensureBackendManagerJwt();
  }, []);

  useEffect(() => {
    if (!backendToken) return;
    let active = true;
    const poll = async () => {
      try {
        const res = await api.whatsappStatus(backendToken);
        if (active && res?.status) setWaStatus(res.status);
      } catch {
        if (active) setWaStatus("OFFLINE");
      }
    };
    void poll();
    const id = window.setInterval(() => void poll(), 8000);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [backendToken]);

  const handleLogout = () => {
    logout();
    navigate("/login");
  };

  return (
    <div className="app-layout">
      <aside className="sidebar">
        <div className="sidebar-logo">
          ⚡ Volt<span>Fleet</span>
        </div>
        <nav className="sidebar-nav">
          <div className="nav-label">Management</div>
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={`/manager/${n.to}`}
              className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}
            >
              <span>{n.icon}</span> {n.label}
            </NavLink>
          ))}

          <div className="nav-label">EV FleetOS Live</div>
          {ENGINE_NAV.map((n) => (
            <NavLink
              key={n.to}
              to={`/manager/${n.to}`}
              className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}
            >
              <span>{n.icon}</span> {n.label}
            </NavLink>
          ))}

          <button
            type="button"
            className="nav-item"
            style={{ width: "calc(100% - 1rem)", background: "transparent", border: "none", textAlign: "left" }}
            onClick={() => setShowWaModal(true)}
          >
            <span>💬</span>
            <span>
              WhatsApp{" "}
              <small style={{ color: waStatus === "CONNECTED" ? "var(--success)" : "var(--warning)" }}>
                ({waStatus === "CONNECTED" ? "Linked" : waStatus})
              </small>
            </span>
          </button>

          <button
            type="button"
            className="nav-item"
            style={{ width: "calc(100% - 1rem)", background: "transparent", border: "none", textAlign: "left" }}
            onClick={() => setShowJuryModal(true)}
          >
            <span>🎯</span> Jury Demo &amp; QRs
          </button>
        </nav>

        <div className="sidebar-footer">
          <div className="user-chip">
            <div className="avatar">{(user?.name || "M")[0]}</div>
            <div>
              <div className="name">{user?.name}</div>
              <div className="role-lbl">Fleet Manager</div>
            </div>
          </div>
          <button className="btn-logout" onClick={handleLogout}>
            Logout
          </button>
        </div>
      </aside>
      <div className="main-content">
        <Outlet />
      </div>

      <WhatsAppPairingModal open={showWaModal} onClose={() => setShowWaModal(false)} />
      {backendToken && (
        <JuryDemoHubModal
          open={showJuryModal}
          token={backendToken}
          onClose={() => setShowJuryModal(false)}
        />
      )}
    </div>
  );
}
