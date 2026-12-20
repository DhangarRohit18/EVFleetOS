"""Cryptographic QR generation, PNG encoding, and printable demo sheet builder."""

from __future__ import annotations

import base64
import html
import io
import re
import time
from typing import Optional

import qrcode
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import get_ed25519_public_key_info, sign_qr_payload
from app.db.enums import ChargerType
from app.db.models import ChargingStation, Vehicle
from app.schemas.qr_sync import QrGenerateOut


def format_vehicle_qr_id(vehicle_id: int) -> str:
    return f"EV-{vehicle_id:02d}"


def format_station_qr_id(station: ChargingStation) -> str:
    if station.charger_type == ChargerType.AC and station.id == 1:
        return "CS-DEPOT"
    return f"CS-{station.id:02d}"


def resolve_vehicle_ref(db: Session, ref: str) -> Optional[Vehicle]:
    """Resolve vehicle from numeric ID, EV-01 code, or registration number."""
    cleaned = ref.strip()
    if cleaned.isdigit():
        return db.get(Vehicle, int(cleaned))
    match = re.fullmatch(r"EV-(\d+)", cleaned, flags=re.IGNORECASE)
    if match:
        return db.get(Vehicle, int(match.group(1)))
    return db.scalar(select(Vehicle).where(Vehicle.reg_number == cleaned))


def resolve_station_ref(
    db: Session, ref: str, port_override: Optional[int] = None
) -> tuple[Optional[ChargingStation], int]:
    """Resolve station and port from numeric ID, CS-DEPOT, CS-02, or composite CS-1-P2 / 1-2."""
    cleaned = ref.strip()
    port = port_override or 1

    # Composite patterns like "1-2", "1:2", "CS-DEPOT-P2", "CS-01-P2"
    comp = re.fullmatch(r"(.+?)(?:[-:]P?(\d+))", cleaned, flags=re.IGNORECASE)
    if comp and not re.fullmatch(r"CS-\d+", cleaned, flags=re.IGNORECASE):
        base_ref = comp.group(1)
        if port_override is None:
            port = int(comp.group(2))
    else:
        base_ref = cleaned

    station: Optional[ChargingStation] = None
    if base_ref.isdigit():
        station = db.get(ChargingStation, int(base_ref))
    elif base_ref.upper() == "CS-DEPOT":
        station = db.scalar(
            select(ChargingStation)
            .where(ChargingStation.charger_type == ChargerType.AC)
            .order_by(ChargingStation.id.asc())
            .limit(1)
        )
    else:
        cs_match = re.fullmatch(r"CS-(\d+)", base_ref, flags=re.IGNORECASE)
        if cs_match:
            station = db.get(ChargingStation, int(cs_match.group(1)))
        else:
            station = db.scalar(select(ChargingStation).where(ChargingStation.name == base_ref))

    return station, port


def build_signed_vehicle_qr(
    vehicle: Vehicle, *, ttl_hours: Optional[int] = None
) -> tuple[dict, str]:
    settings = get_settings()
    ttl = ttl_hours if ttl_hours is not None else settings.qr_default_ttl_hours
    exp_ts = int(time.time()) + ttl * 3600
    unsigned = {
        "type": "VEH",
        "id": format_vehicle_qr_id(vehicle.id),
        "reg": vehicle.reg_number,
        "cap_kwh": round(vehicle.battery_capacity_kwh, 1),
        "wh_km": round(vehicle.base_wh_per_km, 1),
        "exp": exp_ts,
    }
    return sign_qr_payload(unsigned)


def build_signed_bay_qr(
    station: ChargingStation, *, port: int = 1, ttl_hours: Optional[int] = None
) -> tuple[dict, str]:
    settings = get_settings()
    ttl = ttl_hours if ttl_hours is not None else settings.qr_default_ttl_hours
    exp_ts = int(time.time()) + ttl * 3600
    unsigned = {
        "type": "BAY",
        "station_id": format_station_qr_id(station),
        "port": port,
        "charger_type": station.charger_type.value,
        "max_kw": round(station.max_power_kw, 1),
        "exp": exp_ts,
    }
    return sign_qr_payload(unsigned)


def render_qr_png_bytes(compact_json: str) -> bytes:
    """Render compact signed JSON string into a crisp high-contrast PNG image."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(compact_json)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_qr_bundle(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    port: Optional[int] = None,
    ttl_hours: Optional[int] = None,
) -> tuple[QrGenerateOut, bytes]:
    """Generate signed QR payload + PNG bytes for a vehicle or charging bay."""
    normalized_type = entity_type.strip().upper()
    pub_info = get_ed25519_public_key_info()

    if normalized_type in ("VEH", "VEHICLE"):
        vehicle = resolve_vehicle_ref(db, entity_id)
        if vehicle is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Vehicle '{entity_id}' not found.",
            )
        signed_dict, compact_json = build_signed_vehicle_qr(vehicle, ttl_hours=ttl_hours)
        norm_id = format_vehicle_qr_id(vehicle.id)
        out_type = "VEH"
    elif normalized_type in ("BAY", "STATION"):
        station, resolved_port = resolve_station_ref(db, entity_id, port_override=port)
        if station is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Charging station '{entity_id}' not found.",
            )
        if resolved_port < 1 or resolved_port > station.total_ports:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Port {resolved_port} out of range (1..{station.total_ports}) for '{station.name}'.",
            )
        signed_dict, compact_json = build_signed_bay_qr(
            station, port=resolved_port, ttl_hours=ttl_hours
        )
        norm_id = f"{format_station_qr_id(station)}-P{resolved_port}"
        out_type = "BAY"
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="entity_type must be 'VEH' (vehicle) or 'BAY' (station bay).",
        )

    png_bytes = render_qr_png_bytes(compact_json)
    png_b64 = base64.b64encode(png_bytes).decode("ascii")
    out = QrGenerateOut(
        entity_type=out_type,
        entity_id=norm_id,
        payload=signed_dict,
        payload_json=compact_json,
        qr_png_base64=png_b64,
        qr_data_uri=f"data:image/png;base64,{png_b64}",
        public_key_b64=pub_info["public_key_b64"],
    )
    return out, png_bytes


def render_printable_sheet_html(db: Session) -> str:
    """Render an A4 print-ready HTML sheet of all Vehicle and Charger Bay Ed25519 QRs."""
    pub_info = get_ed25519_public_key_info()
    vehicles = db.scalars(select(Vehicle).order_by(Vehicle.id.asc())).all()
    stations = db.scalars(select(ChargingStation).order_by(ChargingStation.id.asc())).all()

    veh_cards: list[str] = []
    for v in vehicles:
        _, compact_json = build_signed_vehicle_qr(v)
        b64 = base64.b64encode(render_qr_png_bytes(compact_json)).decode("ascii")
        veh_cards.append(
            f"""
            <div class="card">
              <div class="badge veh">VEHICLE HANDOVER</div>
              <h3>{html.escape(v.reg_number)} ({html.escape(format_vehicle_qr_id(v.id))})</h3>
              <p class="meta">{html.escape(v.model)} | {v.battery_capacity_kwh} kWh | {v.base_wh_per_km} Wh/km | Max {v.max_payload_kg:.0f} kg</p>
              <img src="data:image/png;base64,{b64}" alt="QR {html.escape(v.reg_number)}" />
              <code>{html.escape(compact_json)}</code>
            </div>
            """
        )

    bay_cards: list[str] = []
    for stn in stations:
        code = format_station_qr_id(stn)
        for port in range(1, stn.total_ports + 1):
            _, compact_json = build_signed_bay_qr(stn, port=port)
            b64 = base64.b64encode(render_qr_png_bytes(compact_json)).decode("ascii")
            bay_cards.append(
                f"""
                <div class="card">
                  <div class="badge bay">{html.escape(stn.charger_type.value)} CHARGER BAY</div>
                  <h3>{html.escape(stn.name)} — Port #{port}</h3>
                  <p class="meta">{html.escape(code)} | Max {stn.max_power_kw} kW | Site Cap {stn.site_grid_cap_kw} kW</p>
                  <img src="data:image/png;base64,{b64}" alt="QR {html.escape(code)} Port {port}" />
                  <code>{html.escape(compact_json)}</code>
                </div>
                """
            )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>EV FleetOS — Ed25519 Signed QR Printable Sheet</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 24px; color: #0f172a; background: #f8fafc; }}
    header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 2px solid #cbd5e1; padding-bottom: 12px; margin-bottom: 20px; }}
    .pubkey {{ font-family: monospace; font-size: 12px; background: #e2e8f0; padding: 6px 10px; border-radius: 6px; word-break: break-all; }}
    button.print-btn {{ background: #0f766e; color: #fff; border: none; padding: 10px 16px; border-radius: 8px; font-weight: 600; cursor: pointer; }}
    h2 {{ margin-top: 28px; color: #1e293b; border-left: 4px solid #0f766e; padding-left: 10px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 16px; }}
    .card {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 14px; text-align: center; break-inside: avoid; page-break-inside: avoid; }}
    .card h3 {{ font-size: 15px; margin: 8px 0 4px; }}
    .card .meta {{ font-size: 12px; color: #475569; margin: 0 0 10px; }}
    .card img {{ width: 170px; height: 170px; display: block; margin: 0 auto 8px; }}
    .card code {{ display: block; font-size: 9px; color: #334155; background: #f1f5f9; padding: 6px; border-radius: 6px; word-break: break-all; text-align: left; }}
    .badge {{ display: inline-block; font-size: 10px; font-weight: 700; padding: 3px 8px; border-radius: 999px; letter-spacing: 0.04em; }}
    .badge.veh {{ background: #dbeafe; color: #1d4ed8; }}
    .badge.bay {{ background: #dcfce7; color: #15803d; }}
    @media print {{
      body {{ background: #fff; margin: 10px; }}
      button.print-btn {{ display: none; }}
    }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1 style="margin:0 0 6px;">EV FleetOS — Offline-Verifiable Signed QR Sheet</h1>
      <div class="pubkey">Ed25519 Public Key (Base64): {html.escape(pub_info['public_key_b64'])}</div>
    </div>
    <button class="print-btn" onclick="window.print()">Print QR Sheet</button>
  </header>

  <h2>Vehicle Handover QRs ({len(veh_cards)})</h2>
  <div class="grid">{''.join(veh_cards)}</div>

  <h2>Charging Bay QRs ({len(bay_cards)})</h2>
  <div class="grid">{''.join(bay_cards)}</div>
</body>
</html>"""
