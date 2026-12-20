import React, { useEffect, useState } from "react";
import QRCode from "qrcode";
import {
  Check,
  CheckCircle2,
  Chrome,
  Copy,
  ExternalLink,
  Loader2,
  QrCode,
  RefreshCw,
  Smartphone,
  WifiOff,
  X,
} from "lucide-react";
import { API_BASE_URL, WHATSAPP_BOT_URL, api } from "../../api/client";
import type { QrGenerateOut } from "../../api/types";

interface JuryDemoHubModalProps {
  open: boolean;
  token: string;
  onClose: () => void;
}

const EXTENSION_PATH = "c:\\Users\\user\\OneDrive\\Desktop\\Competition\\EVFleetOS\\extension";
const SAMPLE_ERP_ORDER =
  "URGENT | EXT-901 | Koramangala Depot -> Whitefield Hub | 320 kg | 60 min";

export const JuryDemoHubModal: React.FC<JuryDemoHubModalProps> = ({
  open,
  token,
  onClose,
}) => {
  const [waState, setWaState] = useState<{
    status: string;
    qr?: string | null;
    qrDataUrl?: string | null;
    phone?: string | null;
    jid?: string | null;
    message?: string | null;
  }>({ status: "CONNECTING" });
  const [waQrImg, setWaQrImg] = useState<string | null>(null);
  const [vehQr, setVehQr] = useState<QrGenerateOut | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [refreshNonce, setRefreshNonce] = useState(0);

  useEffect(() => {
    if (!open || !token) return;
    let active = true;
    let ws: WebSocket | null = null;
    let pollId: number | null = null;

    const applyWa = async (payload: typeof waState) => {
      if (!active) return;
      setWaState(payload);
      if (payload.qrDataUrl) {
        setWaQrImg(payload.qrDataUrl);
      } else if (payload.qr) {
        try {
          const url = await QRCode.toDataURL(payload.qr, { width: 220, margin: 2 });
          if (active) setWaQrImg(url);
        } catch {
          if (active) setWaQrImg(null);
        }
      } else {
        setWaQrImg(null);
      }
    };

    const fetchWaHttp = async () => {
      try {
        const res = await api.whatsappStatus(token);
        await applyWa(res);
      } catch {
        if (active) setWaState({ status: "OFFLINE", message: `Worker offline at ${WHATSAPP_BOT_URL}` });
      }
    };

    void api
      .generateQr(token, "VEH", "EV-01")
      .then((res) => {
        if (active) setVehQr(res);
      })
      .catch(() => {});

    const startPolling = () => {
      if (pollId !== null || !active) return;
      void fetchWaHttp();
      pollId = window.setInterval(() => void fetchWaHttp(), 3000);
    };

    try {
      const wsUrl = `${API_BASE_URL.replace(/^http/, "ws")}/bot/whatsapp/ws?token=${encodeURIComponent(token)}`;
      ws = new WebSocket(wsUrl);
      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(String(evt.data));
          void applyWa(parsed);
        } catch {
          // ignore
        }
      };
      ws.onerror = () => startPolling();
      ws.onclose = () => startPolling();
    } catch {
      startPolling();
    }

    return () => {
      active = false;
      if (ws) ws.close();
      if (pollId !== null) clearInterval(pollId);
    };
  }, [open, token, refreshNonce]);

  const handleCopy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(null), 1800);
    } catch {
      // clipboard fallback ignored
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto">
      <div className="w-full max-w-4xl rounded-2xl border border-slate-700 bg-surface shadow-2xl overflow-hidden my-6">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5 bg-obsidian">
          <div className="flex items-center gap-2.5">
            <QrCode className="w-5 h-5 text-emerald-400" />
            <div>
              <h3 className="text-sm font-bold text-white">
                Jury Demo Launchpad · WhatsApp Baileys QR, Chrome Extension &amp; Offline Android QR
              </h3>
              <p className="text-[11px] text-slate-400">
                Single-backend omnichannel dispatch proof across Web, Baileys v7.2.4, Chrome MV3 &amp; Room Offline App
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 p-1.5 text-slate-400 hover:text-white"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
          {/* Column 1: Live WhatsApp Baileys v7.2.4 Pairing QR */}
          <div className="rounded-xl border border-slate-800 bg-obsidian p-4 flex flex-col justify-between space-y-3">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-300">
                  <Smartphone className="w-4 h-4" />
                  <span>1. Link WhatsApp Bot</span>
                </span>
                <button
                  type="button"
                  onClick={async () => {
                    setWaState({ status: "CONNECTING" });
                    try {
                      const fresh = await api.whatsappRegenerate(token);
                      setWaState(fresh);
                      if (fresh.qrDataUrl) setWaQrImg(fresh.qrDataUrl);
                    } catch {
                      // fallback to refreshNonce
                    }
                    setRefreshNonce((n) => n + 1);
                  }}
                  className="text-[10px] text-cyan-300 hover:text-cyan-200 inline-flex items-center gap-1 font-semibold"
                >
                  <RefreshCw className="w-3 h-3" />
                  <span>Regenerate QR</span>
                </button>
              </div>
              <p className="text-[11px] text-slate-400">
                Single-process Baileys <code className="text-slate-200">v7.2.4</code> +{" "}
                <code className="text-slate-200">useSqliteAuthState</code>
              </p>

              <div className="rounded-lg border border-slate-800 bg-surface p-3 text-center">
                {waState.status === "CONNECTED" ? (
                  <div className="py-5 space-y-1.5">
                    <CheckCircle2 className="w-10 h-10 text-emerald-400 mx-auto" />
                    <div className="font-semibold text-emerald-300">WhatsApp Linked</div>
                    <div className="font-mono text-[11px] text-slate-300">
                      {waState.phone || waState.jid}
                    </div>
                  </div>
                ) : waQrImg ? (
                  <div className="space-y-2">
                    <img
                      src={waQrImg}
                      alt="WhatsApp Baileys QR"
                      className="w-44 h-44 mx-auto rounded bg-white p-1.5"
                    />
                    <div className="text-[11px] text-slate-300">
                      WhatsApp → <strong>Linked Devices</strong> → Scan
                    </div>
                  </div>
                ) : waState.status === "OFFLINE" ? (
                  <div className="py-6 text-rose-300 space-y-1.5">
                    <WifiOff className="w-8 h-8 mx-auto text-rose-400" />
                    <div>{waState.message || "Worker offline"}</div>
                  </div>
                ) : (
                  <div className="py-8 text-slate-400 space-y-2">
                    <Loader2 className="w-7 h-7 animate-spin text-cyan-400 mx-auto" />
                    <div>Waiting for Baileys QR...</div>
                  </div>
                )}
              </div>
            </div>

            <div className="rounded border border-slate-800 bg-surface/60 p-2.5 text-[11px] text-slate-300 space-y-1">
              <div className="font-semibold text-white">Live Reply Commands:</div>
              <div className="font-mono text-cyan-300">1 · SOC 22 · CHARGE · DONE</div>
              <div className="text-slate-400">
                Anti-ban guard: whitelist only (+91 9845000101..205)
              </div>
            </div>
          </div>

          {/* Column 2: Chrome Manifest V3 Extension */}
          <div className="rounded-xl border border-slate-800 bg-obsidian p-4 flex flex-col justify-between space-y-3">
            <div className="space-y-2.5">
              <div className="flex items-center gap-1.5 font-semibold text-cyan-300">
                <Chrome className="w-4 h-4" />
                <span>2. Chrome Toolbar Popup Extension</span>
              </div>
              <p className="text-[11px] text-slate-400">
                Manifest V3 <code className="text-slate-200">default_popup</code> captures orders directly from any ERP, Sheet, or Email.
              </p>

              <ol className="list-decimal list-inside space-y-1.5 text-[11px] text-slate-200">
                <li>
                  Open <code className="rounded bg-surface px-1 py-0.5 text-cyan-300">chrome://extensions</code>
                </li>
                <li>Toggle <strong>Developer mode</strong> ON (top-right)</li>
                <li>Click <strong>Load unpacked</strong> &amp; select folder:</li>
              </ol>

              <div className="rounded-lg border border-slate-700 bg-surface p-2 flex items-center justify-between gap-2">
                <code className="text-[10px] text-emerald-300 truncate">{EXTENSION_PATH}</code>
                <button
                  type="button"
                  onClick={() => void handleCopy("ext", EXTENSION_PATH)}
                  className="shrink-0 rounded bg-slate-800 hover:bg-slate-700 px-2 py-1 text-[10px] text-white inline-flex items-center gap-1"
                >
                  {copiedKey === "ext" ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                  <span>{copiedKey === "ext" ? "Copied" : "Copy"}</span>
                </button>
              </div>

              <div className="space-y-1 pt-1">
                <div className="text-[11px] font-semibold text-white">
                  Jury Highlight Test Snippet (Right-click → Send to EV FleetOS):
                </div>
                <div className="rounded-lg border border-slate-700 bg-surface p-2 flex items-center justify-between gap-2">
                  <code className="text-[10px] text-amber-200 break-all">{SAMPLE_ERP_ORDER}</code>
                  <button
                    type="button"
                    onClick={() => void handleCopy("ord", SAMPLE_ERP_ORDER)}
                    className="shrink-0 rounded bg-slate-800 hover:bg-slate-700 px-2 py-1 text-[10px] text-white inline-flex items-center gap-1"
                  >
                    {copiedKey === "ord" ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                    <span>{copiedKey === "ord" ? "Copied" : "Copy"}</span>
                  </button>
                </div>
              </div>
            </div>

            <div className="rounded border border-slate-800 bg-surface/60 p-2.5 text-[11px] text-slate-300 space-y-1">
              <div className="font-semibold text-emerald-300">
                Zero-Login Fleet Manager Mode
              </div>
              <div className="text-slate-400">
                Opens directly as <code className="text-white">Meera Nair (MANAGER)</code> — ready to dispatch immediately.
              </div>
            </div>
          </div>

          {/* Column 3: Offline-First Android Ed25519 QR */}
          <div className="rounded-xl border border-slate-800 bg-obsidian p-4 flex flex-col justify-between space-y-3">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-amber-300">
                  3. Offline Android Driver QR
                </span>
                <a
                  href={api.printableQrSheetUrl()}
                  target="_blank"
                  rel="noreferrer"
                  className="text-[10px] text-cyan-300 hover:text-cyan-200 inline-flex items-center gap-1"
                >
                  <span>Full Print Sheet</span>
                  <ExternalLink className="w-3 h-3" />
                </a>
              </div>
              <p className="text-[11px] text-slate-400">
                Ed25519-signed Vehicle Handover QR verified in <strong>Airplane Mode</strong> via cached public key.
              </p>

              <div className="rounded-lg border border-slate-800 bg-surface p-3 text-center">
                {vehQr ? (
                  <div className="space-y-1.5">
                    <img
                      src={vehQr.qr_data_uri}
                      alt="Signed Vehicle Handover QR EV-01"
                      className="w-44 h-44 mx-auto rounded bg-white p-1.5"
                    />
                    <div className="text-[11px] font-mono text-emerald-300">
                      EV-01 · KA-01-EV-1001
                    </div>
                  </div>
                ) : (
                  <div className="py-10 text-slate-400">Generating signed QR...</div>
                )}
              </div>
            </div>

            <div className="rounded border border-slate-800 bg-surface/60 p-2.5 text-[11px] text-slate-300 space-y-1">
              <div>
                Driver Login: <code className="text-emerald-300">arjun.driver@evfleetos.in</code>
              </div>
              <div className="text-slate-400">
                Turn Airplane Mode ON → Scan above → Queue updates offline → Turn OFF to auto-sync via WorkManager!
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
