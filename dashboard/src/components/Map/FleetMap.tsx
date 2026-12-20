import React, { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { LocateFixed, Navigation, Play, Pause, Radio } from "lucide-react";
import { api } from "../../api/client";
import type {
  ChargingStation,
  Delivery,
  NearbyResponse,
  RouteMatrixEntry,
  Vehicle,
} from "../../api/types";

interface FleetMapProps {
  token?: string;
  vehicles: Vehicle[];
  stations: ChargingStation[];
  deliveries: Delivery[];
  routeMatrix: RouteMatrixEntry[];
  selectedDeliveryId: number | null;
  onSelectVehicle?: (vehicleId: number) => void;
  onSelectDelivery?: (deliveryId: number) => void;
}

function getSocColor(socPct: number): string {
  if (socPct > 50) return "#10b981"; // green > 50%
  if (socPct >= 20) return "#f59e0b"; // amber 20-50%
  return "#ef4444"; // red < 20%
}

export const FleetMap: React.FC<FleetMapProps> = ({
  token,
  vehicles,
  stations,
  deliveries,
  routeMatrix,
  selectedDeliveryId,
  onSelectVehicle,
  onSelectDelivery,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerGroupRef = useRef<L.LayerGroup | null>(null);

  const [gpsPoint, setGpsPoint] = useState<{ lat: number; lng: number; label: string } | null>(null);
  const [nearby, setNearby] = useState<NearbyResponse | null>(null);
  const [gpsBusy, setGpsBusy] = useState(false);
  const [simMotion, setSimMotion] = useState(false);
  const [simStep, setSimStep] = useState(0);

  const queryNearby = useCallback(
    async (lat: number, lng: number, label: string) => {
      setGpsPoint({ lat, lng, label });
      if (!token) return;
      try {
        const res = await api.nearby(token, lat, lng, 35);
        setNearby(res);
      } catch {
        // non-blocking UI enhancement
      }
    },
    [token]
  );

  // Run initial Koramangala Depot nearby scan once on load so Nearby bar is always informative
  useEffect(() => {
    if (!gpsPoint && token) {
      void queryNearby(12.9352, 77.6245, "Koramangala Depot (Default Hub)");
    }
  }, [gpsPoint, token, queryNearby]);

  // Smooth simulated motion tick for ON_TRIP vehicles when presenter toggles Sim Live Motion
  useEffect(() => {
    if (!simMotion) return;
    const id = window.setInterval(() => {
      setSimStep((s) => (s + 1) % 1000);
    }, 2500);
    return () => clearInterval(id);
  }, [simMotion]);

  const handleLocateBrowser = () => {
    setGpsBusy(true);
    if (!navigator.geolocation) {
      void queryNearby(12.9352, 77.6245, "Koramangala Dispatch Hub").finally(() =>
        setGpsBusy(false)
      );
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = Number(pos.coords.latitude.toFixed(5));
        const lng = Number(pos.coords.longitude.toFixed(5));
        mapRef.current?.flyTo([lat, lng], 13, { duration: 0.7 });
        void queryNearby(lat, lng, "Live Browser GPS").finally(() => setGpsBusy(false));
      },
      () => {
        // Fallback to Indiranagar Corridor if host browser denies geolocation
        mapRef.current?.flyTo([12.9784, 77.6408], 13, { duration: 0.7 });
        void queryNearby(12.9784, 77.6408, "Indiranagar Live Pin").finally(() =>
          setGpsBusy(false)
        );
      },
      { timeout: 4000, maximumAge: 15000 }
    );
  };

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, {
      center: [12.955, 77.625],
      zoom: 12,
      zoomControl: true,
    });

    L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
      attribution: "&copy; OpenStreetMap &copy; CARTO",
      maxZoom: 19,
    }).addTo(map);

    map.on("click", (evt: L.LeafletMouseEvent) => {
      const lat = Number(evt.latlng.lat.toFixed(5));
      const lng = Number(evt.latlng.lng.toFixed(5));
      void queryNearby(lat, lng, "Map Pin Reference");
    });

    const layerGroup = L.layerGroup().addTo(map);
    mapRef.current = map;
    layerGroupRef.current = layerGroup;

    return () => {
      map.remove();
      mapRef.current = null;
      layerGroupRef.current = null;
    };
  }, [queryNearby]);

  useEffect(() => {
    const group = layerGroupRef.current;
    if (!group) return;
    group.clearLayers();

    const matrixMap = new Map<string, RouteMatrixEntry>();
    for (const entry of routeMatrix) {
      matrixMap.set(`${entry.origin_id}__${entry.dest_id}`, entry);
    }

    // 0. Nearby GPS Reference Beacon & Proximity Sightlines
    if (gpsPoint) {
      L.circle([gpsPoint.lat, gpsPoint.lng], {
        radius: 3500,
        color: "#06b6d4",
        weight: 1,
        dashArray: "4 5",
        fillColor: "#06b6d4",
        fillOpacity: 0.06,
      }).addTo(group);

      const userIcon = L.divIcon({
        className: "",
        iconSize: [26, 26],
        iconAnchor: [13, 13],
        html: `<div style="width:26px;height:26px;border-radius:9999px;background:rgba(6,182,212,0.28);display:flex;align-items:center;justify-content:center;"><div style="width:12px;height:12px;border-radius:9999px;background:#06b6d4;border:2px solid #ffffff;"></div></div>`,
      });
      L.marker([gpsPoint.lat, gpsPoint.lng], { icon: userIcon })
        .bindPopup(
          `<div style="font-size:12px;"><strong>${gpsPoint.label}</strong><br/><span>${gpsPoint.lat}, ${gpsPoint.lng}</span></div>`
        )
        .addTo(group);

      if (nearby?.nearest_available_ev) {
        L.polyline(
          [
            [gpsPoint.lat, gpsPoint.lng],
            [nearby.nearest_available_ev.lat, nearby.nearest_available_ev.lng],
          ],
          { color: "#10b981", weight: 2, dashArray: "6 5", opacity: 0.85 }
        ).addTo(group);
      }
      if (nearby?.nearest_online_station) {
        L.polyline(
          [
            [gpsPoint.lat, gpsPoint.lng],
            [nearby.nearest_online_station.lat, nearby.nearest_online_station.lng],
          ],
          { color: "#f59e0b", weight: 2, dashArray: "3 5", opacity: 0.85 }
        ).addTo(group);
      }
    }

    // 1. Charging Stations
    for (const stn of stations) {
      const color = stn.charger_type === "DC" ? "#f59e0b" : "#06b6d4";
      const icon = L.divIcon({
        className: "",
        iconSize: [28, 28],
        iconAnchor: [14, 14],
        html: `<div style="width:28px;height:28px;border-radius:8px;background:#0f172a;border:2px solid ${color};display:flex;align-items:center;justify-content:center;color:${color};font-size:11px;font-weight:800;box-shadow:0 2px 10px rgba(0,0,0,0.6);">${stn.charger_type}</div>`,
      });
      L.marker([stn.lat, stn.lng], { icon })
        .bindPopup(
          `<div style="font-size:12px;">
            <strong>${stn.name}</strong><br/>
            <span>Type: ${stn.charger_type} · Max ${stn.max_power_kw} kW</span><br/>
            <span>Ports: ${stn.available_ports}/${stn.total_ports} free</span><br/>
            <span>Grid Cap: ${stn.site_grid_cap_kw} kW</span>
          </div>`
        )
        .addTo(group);
    }

    // 2. Delivery Pins & Route Polylines
    for (const deliv of deliveries) {
      if (deliv.status === "CANCELLED") continue;
      const isSelected = deliv.id === selectedDeliveryId;
      const key = `${deliv.order_code}_PICKUP__${deliv.order_code}_DROP`;
      const cached = matrixMap.get(key);
      const polyCoords: [number, number][] =
        cached && cached.polyline_json.length >= 2
          ? cached.polyline_json
          : [
              [deliv.pickup_lat, deliv.pickup_lng],
              [deliv.drop_lat, deliv.drop_lng],
            ];

      const lineColor = isSelected
        ? "#10b981"
        : deliv.priority === "URGENT"
          ? "#f97316"
          : "#38bdf8";

      const poly = L.polyline(polyCoords, {
        color: lineColor,
        weight: isSelected ? 4 : 2,
        opacity: isSelected ? 0.95 : 0.45,
        dashArray: deliv.status === "PENDING" ? "5 6" : undefined,
      });
      poly.on("click", () => onSelectDelivery?.(deliv.id));
      poly.addTo(group);

      const dropMarker = L.circleMarker([deliv.drop_lat, deliv.drop_lng], {
        radius: isSelected ? 7 : 4.5,
        color: lineColor,
        fillColor: lineColor,
        fillOpacity: 0.85,
        weight: 1.5,
      });
      dropMarker
        .bindPopup(
          `<div style="font-size:12px;">
            <strong>${deliv.order_code}</strong> (${deliv.status})<br/>
            <span>${deliv.pickup_address} → ${deliv.drop_address}</span><br/>
            <span>Payload: ${deliv.payload_kg} kg · ${deliv.distance_km} km</span>
          </div>`
        )
        .on("click", () => onSelectDelivery?.(deliv.id))
        .addTo(group);
    }

    // 3. EV Fleet Markers (with optional simulated motion along active routes)
    for (const v of vehicles) {
      if (v.last_lat == null || v.last_lng == null) continue;
      let renderLat = v.last_lat;
      let renderLng = v.last_lng;

      if (simMotion && v.status === "ON_TRIP") {
        const activeOrder = deliveries.find(
          (d) =>
            d.assigned_vehicle_id === v.id &&
            (d.status === "IN_PROGRESS" || d.status === "ASSIGNED" || d.status === "ACCEPTED")
        );
        if (activeOrder) {
          const frac = ((simStep % 8) + 1) / 9;
          renderLat =
            activeOrder.pickup_lat + (activeOrder.drop_lat - activeOrder.pickup_lat) * frac;
          renderLng =
            activeOrder.pickup_lng + (activeOrder.drop_lng - activeOrder.pickup_lng) * frac;
        }
      }

      const fillColor = getSocColor(v.current_soc_pct);
      const isOffline = v.sync_state === "OFFLINE_CACHED";
      const ringStyle = isOffline
        ? "border: 3px dashed #94a3b8;"
        : "border: 2px solid #0b1118;";
      const extraClass = isOffline ? "ev-marker-offline" : "";

      const evIcon = L.divIcon({
        className: "",
        iconSize: [34, 34],
        iconAnchor: [17, 17],
        html: `<div class="${extraClass}" style="width:34px;height:34px;border-radius:9999px;background:${fillColor};${ringStyle}display:flex;align-items:center;justify-content:center;color:#0b1118;font-size:10px;font-weight:800;box-shadow:0 3px 12px rgba(0,0,0,0.65);">${Math.round(
          v.current_soc_pct
        )}%</div>`,
      });

      const marker = L.marker([renderLat, renderLng], { icon: evIcon });
      marker
        .bindPopup(
          `<div style="font-size:12px;">
            <strong>${v.reg_number}</strong> (${v.model})<br/>
            <span>Status: ${v.status} · SoC: <b>${v.current_soc_pct.toFixed(1)}%</b> · SoH: ${v.soh_pct.toFixed(1)}%</span><br/>
            <span>Source: <b>${simMotion && v.status === "ON_TRIP" ? "SIMULATED_MOTION" : v.data_source}</b> · Sync: <b>${v.sync_state}</b></span>
          </div>`
        )
        .on("click", () => onSelectVehicle?.(v.id))
        .addTo(group);
    }
  }, [
    vehicles,
    stations,
    deliveries,
    routeMatrix,
    selectedDeliveryId,
    gpsPoint,
    nearby,
    simMotion,
    simStep,
    onSelectDelivery,
    onSelectVehicle,
  ]);

  return (
    <div className="rounded-xl border border-slate-800 bg-surface overflow-hidden flex flex-col h-[530px]">
      <div className="px-4 py-2.5 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-white">Live Spatial Dispatch Map</span>
          <span className="hidden sm:inline text-[10px] text-slate-400">
            (Click map or GPS to scan nearby)
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <button
            type="button"
            onClick={handleLocateBrowser}
            disabled={gpsBusy}
            className="inline-flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/15 hover:bg-cyan-500/25 px-2 py-1 text-[11px] font-semibold text-cyan-200 transition"
          >
            <LocateFixed className={`w-3 h-3 ${gpsBusy ? "animate-spin" : ""}`} />
            <span>{gpsBusy ? "Locating..." : "Live My GPS"}</span>
          </button>

          <button
            type="button"
            onClick={() => setSimMotion((m) => !m)}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-semibold transition ${
              simMotion
                ? "border-amber-500/50 bg-amber-500/15 text-amber-200"
                : "border-slate-700 bg-obsidian text-slate-300 hover:text-white"
            }`}
            title="Animate ON_TRIP EVs along route polylines (explicitly labeled SIMULATED)"
          >
            {simMotion ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" />}
            <span>{simMotion ? "Pause Sim" : "Sim Motion"}</span>
          </button>

          <div className="hidden xl:flex items-center gap-2.5 text-slate-300 pl-1">
            <span className="inline-flex items-center gap-1">
              <span className="w-2 h-2 rounded-full bg-emerald-500 inline-block" /> &gt;50%
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2 h-2 rounded-full bg-amber-500 inline-block" /> 20–50%
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2 h-2 rounded-full bg-rose-500 inline-block" /> &lt;20%
            </span>
          </div>
        </div>
      </div>

      <div ref={containerRef} className="w-full flex-1" />

      {/* Real-Time Nearby Proximity Strip */}
      <div className="border-t border-slate-800 bg-obsidian px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex items-center gap-1.5 text-cyan-300 font-medium">
          <Navigation className="w-3.5 h-3.5 shrink-0" />
          <span>{gpsPoint ? gpsPoint.label : "Corridor Radar"}</span>
        </div>

        <div className="flex flex-wrap items-center gap-3 font-mono">
          {nearby?.nearest_available_ev ? (
            <span className="text-emerald-300">
              Nearest Free EV: <strong>{nearby.nearest_available_ev.reg_number}</strong> (
              {nearby.nearest_available_ev.distance_km} km · ~{nearby.nearest_available_ev.eta_min}m ·{" "}
              {nearby.nearest_available_ev.current_soc_pct}%)
            </span>
          ) : (
            <span className="text-slate-400">Scanning nearby available EVs...</span>
          )}

          {nearby?.nearest_online_station && (
            <span className="text-amber-300 flex items-center gap-1">
              <Radio className="w-3 h-3" />
              <span>
                Charger: <strong>{nearby.nearest_online_station.name}</strong> (
                {nearby.nearest_online_station.distance_km} km ·{" "}
                {nearby.nearest_online_station.available_ports}/
                {nearby.nearest_online_station.total_ports} free · ₹
                {nearby.nearest_online_station.rate_inr_per_kwh}/kWh)
              </span>
            </span>
          )}
        </div>
      </div>
    </div>
  );
};
