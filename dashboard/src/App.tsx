import { useEffect } from "react";
import { Routes, Route, Navigate } from "react-router-dom";
import LoadingScreen from "@/components/LoadingScreen";
import LoginPage from "@/pages/LoginPage";
import DriverDashboard from "@/pages/driver/DriverDashboard";
import DriverLayout from "@/pages/driver/DriverLayout";
import DriverPerformance from "@/pages/driver/DriverPerformance";
import DriverTrips from "@/pages/driver/DriverTrips";
import DriverVehicle from "@/pages/driver/DriverVehicle";
import ManagerBattery from "@/pages/manager/ManagerBattery";
import ManagerBehavior from "@/pages/manager/ManagerBehavior";
import ManagerCost from "@/pages/manager/ManagerCost";
import ManagerDashboard from "@/pages/manager/ManagerDashboard";
import ManagerDispatchPage from "@/pages/manager/ManagerDispatchPage";
import ManagerDrivers from "@/pages/manager/ManagerDrivers";
import ManagerFleet from "@/pages/manager/ManagerFleet";
import ManagerLayout from "@/pages/manager/ManagerLayout";
import ManagerMlGuardPage from "@/pages/manager/ManagerMlGuardPage";
import ManagerOmnichannelPage from "@/pages/manager/ManagerOmnichannelPage";
import ManagerReports from "@/pages/manager/ManagerReports";
import { startBackendRealtimeSync, stopBackendRealtimeSync } from "@/services/backendSync";
import { loadAllData } from "@/services/csvLoader";
import { useAuthStore } from "@/store/authStore";
import { useDataStore } from "@/store/dataStore";

function ProtectedRoute({ role, children }: { role: string; children: React.ReactNode }) {
  const user = useAuthStore((s) => s.user);
  if (!user) return <Navigate to="/login" replace />;
  if (user.role !== role) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

export default function App() {
  const { loaded } = useDataStore();
  const user = useAuthStore((s) => s.user);

  useEffect(() => {
    void loadAllData();
    startBackendRealtimeSync();
    return () => stopBackendRealtimeSync();
  }, []);

  if (!loaded) return <LoadingScreen />;

  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />

      <Route
        path="/manager"
        element={
          <ProtectedRoute role="manager">
            <ManagerLayout />
          </ProtectedRoute>
        }
      >
        <Route index element={<Navigate to="dashboard" replace />} />
        <Route path="dashboard" element={<ManagerDashboard />} />
        <Route path="fleet" element={<ManagerFleet />} />
        <Route path="drivers" element={<ManagerDrivers />} />
        <Route path="battery" element={<ManagerBattery />} />
        <Route path="behavior" element={<ManagerBehavior />} />
        <Route path="cost" element={<ManagerCost />} />
        <Route path="reports" element={<ManagerReports />} />
        <Route path="dispatch" element={<ManagerDispatchPage />} />
        <Route path="ml-guard" element={<ManagerMlGuardPage />} />
        <Route path="operations" element={<ManagerOmnichannelPage />} />
      </Route>

      <Route
        path="/driver"
        element={
          <ProtectedRoute role="driver">
            <DriverLayout />
          </ProtectedRoute>
        }
      >
        <Route index element={<Navigate to="dashboard" replace />} />
        <Route path="dashboard" element={<DriverDashboard />} />
        <Route path="trips" element={<DriverTrips />} />
        <Route path="vehicle" element={<DriverVehicle />} />
        <Route path="performance" element={<DriverPerformance />} />
      </Route>

      <Route
        path="*"
        element={
          user ? (
            <Navigate to={user.role === "manager" ? "/manager/dashboard" : "/driver/dashboard"} replace />
          ) : (
            <Navigate to="/login" replace />
          )
        }
      />
    </Routes>
  );
}
