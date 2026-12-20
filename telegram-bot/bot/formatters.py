"""Concise Telegram text formatters for backend IPO responses."""

from __future__ import annotations

from typing import Any


def format_start_menu(chat_id: int) -> str:
    return (
        "EV FleetOS Manager Console (Authorized)\n"
        f"Chat ID: {chat_id} | Role: MANAGER\n\n"
        "Commands:\n"
        "/fleet - Active, charging, idle, offline drivers & pending orders\n"
        "/vehicles - Fleet SoC %, status & [OFFLINE] flags\n"
        "/deliveries - Active & delayed deliveries with assigned EVs\n"
        "/charging - Active & scheduled charging vs site grid cap\n"
        "/alerts - Unresolved low-SoC, conflict & offline alerts\n"
        "/optimize - Run OR-Tools optimizer & view Baseline vs Optimized delta\n"
        "/report - Daily fleet energy, cost & utilization summary"
    )


def format_fleet_summary(summary: dict[str, Any]) -> str:
    f = summary.get("fleet_counts", {})
    d = summary.get("delivery_counts", {})
    disc = summary.get("data_disclosure", {})
    offline_list = summary.get("offline_cached_vehicles", [])

    offline_lines = ""
    if offline_list:
        names = ", ".join(
            f"{v.get('reg_number')} ({v.get('driver_name') or 'Unassigned'})"
            for v in offline_list[:5]
        )
        offline_lines = f"\nOffline Cached: {names}"

    return (
        "FLEET GLANCE\n"
        f"Total EVs: {f.get('total_vehicles', 0)}\n"
        f"Active (On Trip): {f.get('on_trip', 0)}\n"
        f"Charging: {f.get('charging', 0)}\n"
        f"Idle (Available): {f.get('available', 0)} | Maint: {f.get('maintenance', 0)}\n"
        f"Offline Drivers: {f.get('offline_cached', 0)}{offline_lines}\n\n"
        f"Deliveries: {d.get('pending', 0)} pending | {d.get('assigned', 0)} assigned | "
        f"{d.get('in_progress', 0)} in-progress | {d.get('delayed', 0)} delayed\n"
        f"Telemetry: {disc.get('simulated_vehicles', 0)} SIMULATED, "
        f"{disc.get('real_device_vehicles', 0)} DEVICE"
    )


def format_vehicles(vehicles: list[dict[str, Any]]) -> str:
    if not vehicles:
        return "No vehicles registered."
    lines = ["FLEET VEHICLES"]
    for v in vehicles:
        offline_tag = " [OFFLINE]" if v.get("sync_state") == "OFFLINE_CACHED" else ""
        src = "DEV" if v.get("data_source") == "DEVICE" else "SIM"
        lines.append(
            f"- {v['reg_number']} ({v['model']}): {v['current_soc_pct']:.0f}% SoC | "
            f"{v['status']} | {src}{offline_tag}"
        )
    return "\n".join(lines)


def format_deliveries(
    deliveries: list[dict[str, Any]],
    vehicles: list[dict[str, Any]],
) -> str:
    veh_map = {v["id"]: v["reg_number"] for v in vehicles}
    relevant = [
        d
        for d in deliveries
        if d.get("status") in ("ASSIGNED", "ACCEPTED", "IN_PROGRESS", "DELAYED")
    ]
    pending_count = sum(1 for d in deliveries if d.get("status") == "PENDING")

    if not relevant:
        return f"No active or delayed deliveries. ({pending_count} PENDING awaiting optimization)"

    lines = [f"ACTIVE & DELAYED DELIVERIES ({len(relevant)} shown, {pending_count} PENDING)"]
    for d in relevant[:15]:
        ev_reg = veh_map.get(d.get("assigned_vehicle_id"), "Unassigned")
        lines.append(
            f"- {d['order_code']} [{d['status']}/{d['priority']}] -> {ev_reg} | "
            f"{d['pickup_address']} to {d['drop_address']} ({d['payload_kg']:.0f} kg)"
        )
    return "\n".join(lines)


def format_charging(
    sessions: list[dict[str, Any]],
    stations: list[dict[str, Any]],
) -> str:
    lines = ["CHARGING STATIONS & GRID CAPS"]
    for s in stations:
        lines.append(
            f"- {s['name']} ({s['charger_type']}): "
            f"{s['available_ports']}/{s['total_ports']} free | Max {s['max_power_kw']} kW | "
            f"Grid Cap {s['site_grid_cap_kw']} kW"
        )

    active_or_sched = [
        cs for cs in sessions if cs.get("status") in ("ACTIVE", "SCHEDULED")
    ]
    lines.append(f"\nCHARGING SESSIONS ({len(active_or_sched)} active/scheduled)")
    if not active_or_sched:
        lines.append("- None active or scheduled.")
    else:
        for cs in active_or_sched[:10]:
            start_hhmm = str(cs.get("start_time", ""))[11:16]
            end_hhmm = str(cs.get("end_time", ""))[11:16]
            lines.append(
                f"- [{cs['status']}] {cs['reg_number']} @ {cs['station_name']} P{cs['port_no']}: "
                f"{cs['start_soc_pct']:.0f}%->{cs['target_soc_pct']:.0f}% "
                f"({cs['estimated_kw']} kW, {start_hhmm}-{end_hhmm} UTC, {cs['charging_strategy']})"
            )
    return "\n".join(lines)


def format_alerts(summary: dict[str, Any]) -> str:
    alerts = summary.get("active_alerts", [])
    if not alerts:
        return "No unresolved fleet alerts."
    lines = [f"UNRESOLVED ALERTS ({len(alerts)})"]
    for al in alerts[:15]:
        lines.append(f"- [{al['severity']}] #{al['id']}: {al['message']}")
    return "\n".join(lines)


def format_optimize_result(res: dict[str, Any]) -> str:
    run = res.get("optimization_run", {})
    base = run.get("baseline", {})
    opt = run.get("optimized", {})
    delta = run.get("delta", {})
    unserved = res.get("unserved_deliveries", [])

    return (
        f"OPTIMIZATION RUN #{run.get('id')} ({res.get('solver_backend')})\n"
        f"Assigned: {len(res.get('assignments', []))} | Unserved: {len(unserved)}\n"
        f"Baseline vs Optimized (Model Estimate):\n"
        f"- Energy: {base.get('total_kwh', 0):.2f} -> {opt.get('total_kwh', 0):.2f} kWh "
        f"(Saved {delta.get('energy_saved_kwh', 0):+.2f} kWh)\n"
        f"- Cost: INR {base.get('cost_inr', 0):.2f} -> INR {opt.get('cost_inr', 0):.2f} "
        f"(Saved INR {delta.get('cost_saved_inr', 0):+.2f})\n"
        f"- Peak Power: {base.get('peak_kw', 0):.1f} -> {opt.get('peak_kw', 0):.1f} kW\n"
        f"- Missed SLAs: {base.get('missed_windows', 0)} -> {opt.get('missed_windows', 0)}\n"
        f"- Est. Wear Score: {base.get('degradation_score', 0):.2f} -> {opt.get('degradation_score', 0):.2f}"
    )


def format_daily_report(
    summary: dict[str, Any],
    vehicles: list[dict[str, Any]],
    sessions: list[dict[str, Any]],
) -> str:
    f = summary.get("fleet_counts", {})
    d = summary.get("delivery_counts", {})
    opt = summary.get("latest_optimization")
    total_evs = max(int(f.get("total_vehicles", 0)), 1)
    utilized = int(f.get("on_trip", 0)) + int(f.get("charging", 0))
    util_pct = round((utilized / total_evs) * 100.0, 1)
    avg_soc = round(
        sum(float(v.get("current_soc_pct", 0.0)) for v in vehicles) / max(len(vehicles), 1),
        1,
    )
    planned_charge_kwh = round(sum(float(s.get("planned_kwh", 0.0)) for s in sessions), 2)

    lines = [
        "DAILY EV FLEET REPORT (Model Estimates)",
        f"Utilization: {utilized}/{f.get('total_vehicles', 0)} EVs active/charging ({util_pct}%)",
        f"Avg Fleet SoC: {avg_soc}% | Offline Cached: {f.get('offline_cached', 0)}",
        f"Deliveries Completed: {d.get('completed', 0)}/{d.get('total', 0)} | Delayed: {d.get('delayed', 0)}",
        f"Scheduled/Active Charge Volume: {planned_charge_kwh} kWh across {len(sessions)} session(s)",
    ]
    if opt:
        o = opt.get("optimized", {})
        delta = opt.get("delta", {})
        lines.append(
            f"Latest Run #{opt.get('id')}: {o.get('total_kwh', 0):.2f} kWh | "
            f"INR {o.get('cost_inr', 0):.2f} | Est. Savings INR {delta.get('cost_saved_inr', 0):+.2f}"
        )
    else:
        lines.append("Latest Optimization: Not run yet today (run /optimize).")
    return "\n".join(lines)
