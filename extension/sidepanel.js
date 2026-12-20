import {
  DEFAULT_API_BASE_URL,
  DEFAULT_DASHBOARD_URL,
  extensionApi,
  getStorage,
  newUuidV4,
  removeStorage,
  setStorage,
} from "./lib/api.js";
import {
  estimateLegMetrics,
  parseCapturedOrderText,
  resolveHubCoords,
} from "./lib/parser.js";

const el = (id) => document.getElementById(id);

let pollTimer = null;
let activeTab = "DISPATCH";
const RING_CIRC = 131.95;

function setHidden(node, hide) {
  if (!node) return;
  node.classList.toggle("hidden", hide);
}

function showFeedback(node, message, kind) {
  node.textContent = message;
  node.className = `alert ${kind === "ok" ? "alert-ok" : "alert-error"}`;
  setHidden(node, false);
}

function showVerdict(message, ok) {
  const box = el("captureVerdict");
  box.textContent = message;
  box.className = `verdict ${ok ? "verdict-ok" : "verdict-warn"}`;
  setHidden(box, false);
}

function updateRouteDistancePill() {
  const p = el("capPickup")?.value?.trim() || "Koramangala Depot";
  const d = el("capDrop")?.value?.trim() || "Indiranagar 100ft Rd";
  const pc = resolveHubCoords(p, 12.9352, 77.6245);
  const dc = resolveHubCoords(d, 12.9784, 77.6408);
  const leg = estimateLegMetrics(pc.lat, pc.lng, dc.lat, dc.lng);
  const pill = el("routeDistancePill");
  if (pill) {
    pill.textContent = `~${leg.distance_km} km · ${leg.est_duration_min}m`;
  }
}

function applyParsedToForm(rawText) {
  if (!rawText) return;
  el("rawCaptureText").value = rawText;
  const parsed = parseCapturedOrderText(rawText);
  if (parsed.orderCode) el("capOrderCode").value = parsed.orderCode;
  if (parsed.pickup) el("capPickup").value = parsed.pickup;
  if (parsed.drop) el("capDrop").value = parsed.drop;
  if (parsed.payloadKg) el("capPayload").value = String(parsed.payloadKg);
  if (parsed.deadlineMins) el("capDeadlineMins").value = String(parsed.deadlineMins);
  if (parsed.priority) el("capPriority").value = parsed.priority;
  updateRouteDistancePill();
}

async function consumePendingCapture() {
  const stored = await getStorage(["pendingCapture"]);
  if (stored.pendingCapture?.text) {
    applyParsedToForm(stored.pendingCapture.text);
    await removeStorage(["pendingCapture"]);
  }
}

async function ensureManagerSession(forceRefresh = false) {
  const stored = await getStorage(["jwtToken", "userProfile"]);
  if (!forceRefresh && stored.jwtToken && stored.userProfile?.role === "MANAGER") {
    el("userSubtitle").textContent = `${stored.userProfile.name} (${stored.userProfile.role})`;
    return stored.userProfile;
  }
  const res = await extensionApi.autoManagerSession();
  await setStorage({
    jwtToken: res.access_token,
    userProfile: res.user,
  });
  el("userSubtitle").textContent = `${res.user.name} (${res.user.role})`;
  return res.user;
}

async function handleUnauthorized() {
  try {
    await ensureManagerSession(true);
    void refreshSummary();
  } catch (err) {
    el("glanceTimestamp").textContent = "Reconnecting...";
    showFeedback(
      el("glanceFeedback"),
      `Backend unreachable: ${err?.message || "start http://127.0.0.1:8000"}`,
      "error"
    );
  }
}

function activateManagerWorkspace(user) {
  el("userSubtitle").textContent = `${user?.name || "Meera Nair"} (${user?.role || "MANAGER"})`;
  updateRouteDistancePill();
  void refreshSummary();
  void consumePendingCapture();
  startPolling();
}

function escapeHtml(raw) {
  return String(raw ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function statusBadgeClass(st) {
  if (st === "AVAILABLE" || st === "COMPLETED") return "b-mint";
  if (st === "ON_TRIP" || st === "IN_PROGRESS" || st === "ASSIGNED") return "b-green";
  if (st === "CHARGING" || st === "ACCEPTED") return "b-blue";
  if (st === "MAINTENANCE" || st === "DELAYED" || st === "CANCELLED") return "b-red";
  return "b-amber";
}

function renderVehiclesList(vehicles) {
  const host = el("vehiclesList");
  const countSpan = el("countVehicles");
  if (countSpan) countSpan.textContent = String(vehicles.length);
  if (!host) return;

  if (!vehicles.length) {
    host.innerHTML = `<div class="empty-msg">No vehicles loaded.</div>`;
    return;
  }

  host.innerHTML = vehicles
    .slice(0, 12)
    .map((v) => {
      const soc = Math.max(0, Math.min(100, Number(v.current_soc_pct || 0)));
      const barCls = soc > 50 ? "prog-green" : soc > 25 ? "prog-amber" : "prog-red";
      const badgeCls = statusBadgeClass(v.status);
      return `
        <div class="ev-mini-card">
          <div class="ev-mini-top">
            <div>
              <div class="ev-reg">${escapeHtml(v.reg_number)}</div>
              <div class="ev-model">${escapeHtml(v.model)} · SoH ${Math.round(Number(v.soh_pct || 0))}%</div>
            </div>
            <span class="ev-badge ${badgeCls}">${escapeHtml(v.status)}</span>
          </div>
          <div class="prog-track">
            <div class="prog-fill ${barCls}" style="width: ${soc}%"></div>
          </div>
          <div class="ev-specs">
            <span>SoC <strong style="color:#F0F4FF">${soc.toFixed(0)}%</strong></span>
            <span>${escapeHtml(v.battery_capacity_kwh)} kWh</span>
            <span>Cap ${escapeHtml(v.max_payload_kg)} kg</span>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderOrdersList(deliveries) {
  const host = el("ordersList");
  const countSpan = el("countOrders");
  if (countSpan) countSpan.textContent = String(deliveries.length);
  if (!host) return;

  if (!deliveries.length) {
    host.innerHTML = `<div class="empty-msg">No deliveries queued.</div>`;
    return;
  }

  host.innerHTML = deliveries
    .slice(0, 12)
    .map((d) => {
      const badgeCls = statusBadgeClass(d.status);
      const isExt = d.source_channel === "EXTENSION";
      const isUrgent = d.priority === "URGENT";
      return `
        <div class="ev-mini-card">
          <div class="ev-mini-top">
            <div style="display:flex;align-items:center;gap:5px;">
              <span class="ev-reg">${escapeHtml(d.order_code)}</span>
              ${isExt ? `<span class="ev-badge b-mint">EXT</span>` : ""}
              ${isUrgent ? `<span class="ev-badge b-red">URGENT</span>` : ""}
            </div>
            <span class="ev-badge ${badgeCls}">${escapeHtml(d.status)}</span>
          </div>
          <div class="ev-model" style="margin-bottom:4px;">
            ${escapeHtml(d.pickup_address)} &rarr; ${escapeHtml(d.drop_address)}
          </div>
          <div class="ev-specs">
            <span>${Number(d.distance_km || 0).toFixed(1)} km</span>
            <span>${Math.round(Number(d.payload_kg || 0))} kg</span>
            <span>${escapeHtml(d.source_channel)}</span>
          </div>
        </div>
      `;
    })
    .join("");
}

function updateVisualGauges(summary, vehicles) {
  const f = summary.fleet_counts || {};
  const total = Math.max(1, Number(f.total_vehicles || vehicles.length || 1));

  // Fleet status stacked bar segments
  const pct = (n) => `${Math.max(0, Math.round((Number(n || 0) / total) * 100))}%`;
  el("mixActive").style.width = pct(f.on_trip);
  el("mixCharging").style.width = pct(f.charging);
  el("mixIdle").style.width = pct(f.available);
  el("mixMaint").style.width = pct(f.maintenance);

  // Average Fleet SoC SVG Donut Ring
  const avgSoc = vehicles.length
    ? Math.round(vehicles.reduce((acc, v) => acc + Number(v.current_soc_pct || 0), 0) / vehicles.length)
    : 65;
  const arc = el("ringArc");
  const txt = el("ringText");
  if (arc && txt) {
    const offset = RING_CIRC * (1 - Math.max(0, Math.min(100, avgSoc)) / 100);
    arc.setAttribute("stroke-dashoffset", offset.toFixed(2));
    arc.setAttribute("stroke", avgSoc > 50 ? "#00D4AA" : avgSoc > 25 ? "#F59E0B" : "#EF4444");
    txt.textContent = `${avgSoc}%`;
  }
}

async function refreshSummary() {
  try {
    const [summary, vehicles, deliveries] = await Promise.all([
      extensionApi.getSummary(handleUnauthorized),
      extensionApi.getVehicles(handleUnauthorized).catch(() => []),
      extensionApi.getDeliveries(handleUnauthorized).catch(() => []),
    ]);

    const f = summary.fleet_counts || {};
    const d = summary.delivery_counts || {};
    const alertsCount = (summary.active_alerts || []).length;
    const offlineCount = f.offline_cached ?? 0;

    el("kpiActive").textContent = `${f.on_trip ?? 0}/${f.available ?? 0}`;
    el("kpiCharging").textContent = String(f.charging ?? 0);
    el("kpiAlerts").textContent = offlineCount > 0 ? `${alertsCount}·${offlineCount}` : String(alertsCount);
    el("kpiPending").textContent = String((d.pending ?? 0) + (d.assigned ?? 0));
    el("kpiPending").title = `${d.pending ?? 0} pending · ${d.assigned ?? 0} assigned`;
    el("glanceTimestamp").textContent = new Date().toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });

    el("kpiOfflineBox").classList.toggle("kpi-offline-warn", offlineCount > 0);
    updateVisualGauges(summary, vehicles);
    renderVehiclesList(vehicles);
    renderOrdersList(deliveries);
    void refreshNearbyForPickup();
  } catch (err) {
    el("glanceTimestamp").textContent = "Offline";
    showFeedback(el("glanceFeedback"), `Summary error: ${err.message}`, "error");
  }
}

async function refreshNearbyForPickup() {
  const box = el("nearbyPreview");
  if (!box) return;
  try {
    const pickupAddr = el("capPickup")?.value?.trim() || "Koramangala Depot";
    const coords = resolveHubCoords(pickupAddr, 12.9352, 77.6245);
    const res = await extensionApi.getNearby(coords.lat, coords.lng, handleUnauthorized);
    const ev = res.nearest_available_ev;
    const stn = res.nearest_online_station;
    const evTxt = ev ? `${ev.reg_number} (${ev.current_soc_pct}%, ${ev.distance_km}km)` : "None free";
    const stnTxt = stn ? `${stn.name.split(" ")[0]} ${stn.distance_km}km` : "—";
    box.textContent = `${evTxt} · ${stnTxt}`;
    box.title = `Nearest EV: ${ev ? ev.reg_number : "None"} | Charger: ${stn ? stn.name : "—"}`;
  } catch {
    box.textContent = "Hub proximity synced with backend";
  }
}

function switchTab(nextTab) {
  activeTab = nextTab;
  const map = [
    ["DISPATCH", "tabBtnDispatch", "tabPanelDispatch"],
    ["VEHICLES", "tabBtnVehicles", "tabPanelVehicles"],
    ["ORDERS", "tabBtnOrders", "tabPanelOrders"],
  ];
  for (const [key, btnId, panelId] of map) {
    const isSel = key === activeTab;
    el(btnId)?.classList.toggle("active", isSel);
    setHidden(el(panelId), !isSel);
  }
}

function startPolling() {
  stopPolling();
  pollTimer = window.setInterval(() => {
    void refreshSummary();
  }, 5000);
}

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function init() {
  if (chrome.action?.setBadgeText) {
    chrome.action.setBadgeText({ text: "" }).catch(() => {});
  }
  const stored = await getStorage(["apiBaseUrl", "dashboardBaseUrl"]);
  el("inputApiUrl").value = stored.apiBaseUrl || DEFAULT_API_BASE_URL;
  el("inputDashboardUrl").value = stored.dashboardBaseUrl || DEFAULT_DASHBOARD_URL;

  try {
    const mgr = await ensureManagerSession(true);
    activateManagerWorkspace(mgr);
  } catch (err) {
    const fallback = await getStorage(["jwtToken", "userProfile"]);
    if (fallback.jwtToken && fallback.userProfile?.role === "MANAGER") {
      activateManagerWorkspace(fallback.userProfile);
    } else {
      el("userSubtitle").textContent = "Fleet Manager (Connecting...)";
      showFeedback(
        el("glanceFeedback"),
        `Backend error: ${err?.message || "Start FastAPI at http://127.0.0.1:8000"}`,
        "error"
      );
    }
  }

  // Tab navigation
  document.querySelectorAll(".vf-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-tab") || "DISPATCH";
      switchTab(target);
    });
  });

  // Toggle settings panel
  el("btnToggleSettings").addEventListener("click", () => {
    el("settingsPanel").classList.toggle("hidden");
  });

  el("btnSaveSettings").addEventListener("click", async () => {
    const apiBaseUrl = el("inputApiUrl").value.trim() || DEFAULT_API_BASE_URL;
    const dashboardBaseUrl = el("inputDashboardUrl").value.trim() || DEFAULT_DASHBOARD_URL;
    await setStorage({ apiBaseUrl, dashboardBaseUrl });
    setHidden(el("settingsPanel"), true);
    try {
      const mgr = await ensureManagerSession(true);
      activateManagerWorkspace(mgr);
      setHidden(el("glanceFeedback"), true);
    } catch (err) {
      showFeedback(el("glanceFeedback"), `Reconnect failed: ${err.message}`, "error");
    }
  });

  // Open VoltFleet Web Portal
  el("btnOpenDashboard").addEventListener("click", async () => {
    const cfg = await getStorage(["dashboardBaseUrl"]);
    const target = cfg.dashboardBaseUrl || DEFAULT_DASHBOARD_URL;
    chrome.tabs.create({ url: target });
  });

  // Run Optimizer from popup
  el("btnRunOptimizer").addEventListener("click", async () => {
    const btn = el("btnRunOptimizer");
    btn.disabled = true;
    btn.textContent = "Optimizing...";
    setHidden(el("glanceFeedback"), true);
    try {
      const res = await extensionApi.runOptimize({}, handleUnauthorized);
      const delta = res.optimization_run?.delta;
      const msg = delta
        ? `Optimized ${res.assignments.length} orders · Est. ₹${delta.cost_saved_inr.toFixed(1)} saved · -${delta.peak_kw_reduced.toFixed(1)} kW peak`
        : `Optimized ${res.assignments.length} orders.`;
      showFeedback(el("glanceFeedback"), msg, "ok");
      await refreshSummary();
    } catch (err) {
      showFeedback(el("glanceFeedback"), err.message || "Optimize failed.", "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "\u26A1 Optimize";
    }
  });

  // Parse raw pasted text & preset chips
  el("btnParseText").addEventListener("click", () => {
    applyParsedToForm(el("rawCaptureText").value);
    void refreshNearbyForPickup();
  });

  document.querySelectorAll(".preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const sample = chip.getAttribute("data-preset");
      if (sample) {
        applyParsedToForm(sample);
        void refreshNearbyForPickup();
      }
    });
  });

  el("capPickup").addEventListener("input", () => {
    updateRouteDistancePill();
    void refreshNearbyForPickup();
  });
  el("capDrop").addEventListener("input", () => {
    updateRouteDistancePill();
  });

  // Submit delivery -> POST /deliveries (EXTENSION) + instant POST /optimize preview
  el("captureForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = el("btnCaptureSubmit");
    btn.disabled = true;
    btn.textContent = "Evaluating Feasibility...";
    setHidden(el("captureVerdict"), true);

    try {
      const pickupAddr = el("capPickup").value.trim();
      const dropAddr = el("capDrop").value.trim();
      const pickupCoords = resolveHubCoords(pickupAddr, 12.9352, 77.6245);
      const dropCoords = resolveHubCoords(dropAddr, 12.9784, 77.6408);
      const leg = estimateLegMetrics(
        pickupCoords.lat,
        pickupCoords.lng,
        dropCoords.lat,
        dropCoords.lng
      );

      const now = Date.now();
      const deadlineMins = Math.max(15, Number(el("capDeadlineMins").value) || 90);
      const priority = el("capPriority").value;
      const rawCode = el("capOrderCode").value.trim();
      const orderCode = rawCode || `EXT-${newUuidV4().slice(0, 6).toUpperCase()}`;

      const created = await extensionApi.createDelivery(
        {
          order_code: orderCode,
          pickup_address: pickupAddr,
          pickup_lat: pickupCoords.lat,
          pickup_lng: pickupCoords.lng,
          drop_address: dropAddr,
          drop_lat: dropCoords.lat,
          drop_lng: dropCoords.lng,
          distance_km: leg.distance_km,
          est_duration_min: leg.est_duration_min,
          elevation_gain_m: leg.elevation_gain_m,
          payload_kg: Number(el("capPayload").value) || 350,
          window_start: new Date(now + 10 * 60_000).toISOString(),
          window_end: new Date(now + deadlineMins * 60_000).toISOString(),
          priority,
          source_channel: "EXTENSION",
        },
        handleUnauthorized
      );

      const opt = await extensionApi.runOptimize(
        priority === "URGENT" ? { urgent_delivery_ids: [created.id] } : {},
        handleUnauthorized
      );

      const assigned = (opt.assignments || []).find((a) => a.delivery_id === created.id);
      if (assigned) {
        showVerdict(
          `Added ${created.order_code} · Assigned to ${assigned.reg_number} ` +
            `(est. arrival ${assigned.projected_arrival_soc_pct.toFixed(1)}% SoC, ` +
            `${assigned.estimated_kwh.toFixed(2)} kWh). ${assigned.reason_text}`,
          true
        );
      } else {
        const unserved = (opt.unserved_deliveries || []).find(
          (u) => u.delivery_id === created.id
        );
        const reason = unserved?.reason || "No feasible EV within current SoC/window constraints.";
        showVerdict(`Needs Charging / Infeasible: ${reason}`, false);
      }

      el("capOrderCode").value = "";
      await refreshSummary();
    } catch (err) {
      showVerdict(`Error: ${err.message || "Capture failed."}`, false);
    } finally {
      btn.disabled = false;
      btn.textContent = "\u26A1 Submit & Check EV Feasibility";
    }
  });

  // Live capture listeners from right-click context menu
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg?.type === "EVFLEETOS_CAPTURE" && msg.payload?.text) {
      applyParsedToForm(msg.payload.text);
      switchTab("DISPATCH");
    }
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.pendingCapture?.newValue?.text) {
      applyParsedToForm(changes.pendingCapture.newValue.text);
      switchTab("DISPATCH");
      void removeStorage(["pendingCapture"]);
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  void init();
});
