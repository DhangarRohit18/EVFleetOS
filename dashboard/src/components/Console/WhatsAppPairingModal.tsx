import React, { useEffect, useState } from "react";
import QRCode from "qrcode";
import { CheckCircle2, Loader2, QrCode, RefreshCw, Smartphone, WifiOff, X } from "lucide-react";
import { API_BASE_URL, WHATSAPP_BOT_URL, api, getStoredAuth } from "../../api/client";

interface WhatsAppPairingModalProps {
  open: boolean;
  onClose: () => void;
}

interface WorkerStatusPayload {
  status: string;
  qr?: string | null;
  qrDataUrl?: string | null;
  jid?: string | null;
  phone?: string | null;
  message?: string | null;
}

export const WhatsAppPairingModal: React.FC<WhatsAppPairingModalProps> = ({
  open,
  onClose,
}) => {
  const [workerState, setWorkerState] = useState<WorkerStatusPayload>({
    status: "CONNECTING",
  });
  const [qrImageUrl, setQrImageUrl] = useState<string | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [refreshNonce, setRefreshNonce] = useState(0);

  useEffect(() => {
    if (!open) return;
    let active = true;
    let ws: WebSocket | null = null;
    let pollId: number | null = null;
    const { token } = getStoredAuth();

    if (!token) {
      setWorkerState({ status: "OFFLINE" });
      setConnectionError("Sign in as Manager or Operator to access secured WhatsApp pairing.");
      return;
    }

    const applyPayload = async (payload: WorkerStatusPayload) => {
      if (!active) return;
      setWorkerState(payload);
      if (payload.status === "OFFLINE") {
        setQrImageUrl(null);
        setConnectionError(
          payload.message ||
            `Cannot reach /whatsapp-bot worker at ${WHATSAPP_BOT_URL}. Start the Baileys v7.2.4 worker to pair.`
        );
        return;
      }
      setConnectionError(null);
      if (payload.qrDataUrl) {
        setQrImageUrl(payload.qrDataUrl);
      } else if (payload.qr) {
        try {
          const url = await QRCode.toDataURL(payload.qr, { width: 240, margin: 2 });
          if (active) setQrImageUrl(url);
        } catch {
          if (active) setQrImageUrl(null);
        }
      } else {
        setQrImageUrl(null);
      }
    };

    const fetchStatusHttp = async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/bot/whatsapp/status`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = (await res.json()) as WorkerStatusPayload;
        await applyPayload(data);
      } catch {
        if (active) {
          setWorkerState({ status: "OFFLINE" });
          setQrImageUrl(null);
          setConnectionError(
            `Cannot reach /whatsapp-bot worker at ${WHATSAPP_BOT_URL}. Start the Baileys v7.2.4 worker to pair.`
          );
        }
      }
    };

    const startPolling = () => {
      if (pollId !== null || !active) return;
      void fetchStatusHttp();
      pollId = window.setInterval(() => {
        void fetchStatusHttp();
      }, 2500);
    };

    try {
      const wsUrl = `${API_BASE_URL.replace(/^http/, "ws")}/bot/whatsapp/ws?token=${encodeURIComponent(token)}`;
      ws = new WebSocket(wsUrl);
      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(String(evt.data)) as WorkerStatusPayload;
          void applyPayload(parsed);
        } catch {
          // ignore malformed frames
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
  }, [open, refreshNonce]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
      <div className="w-full max-w-md rounded-2xl border border-slate-700 bg-surface p-6 shadow-2xl space-y-4">
        <div className="flex items-center justify-between border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <Smartphone className="w-5 h-5 text-emerald-400" />
            <h3 className="text-sm font-semibold text-white">
              WhatsApp Baileys Pairing (v7.2.4 SQLite Auth)
            </h3>
          </div>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="rounded-xl border border-slate-800 bg-obsidian p-5 text-center space-y-3">
          {workerState.status === "CONNECTED" ? (
            <div className="space-y-2 py-4">
              <CheckCircle2 className="w-12 h-12 text-emerald-400 mx-auto" />
              <p className="text-sm font-semibold text-emerald-300">WhatsApp Linked</p>
              <p className="text-xs text-slate-300 font-mono">
                {workerState.phone || workerState.jid || "Active Baileys session"}
              </p>
            </div>
          ) : qrImageUrl ? (
            <div className="space-y-3">
              <img
                src={qrImageUrl}
                alt="WhatsApp Baileys Pairing QR"
                className="w-56 h-56 mx-auto rounded-lg bg-white p-2"
              />
              <p className="text-xs text-slate-300">
                Open WhatsApp → <strong>Linked Devices</strong> → Scan QR code
              </p>
            </div>
          ) : connectionError ? (
            <div className="space-y-2 py-4 text-rose-300">
              <WifiOff className="w-10 h-10 mx-auto text-rose-400" />
              <p className="text-xs font-medium">{connectionError}</p>
            </div>
          ) : (
            <div className="space-y-2 py-6 text-slate-300">
              <Loader2 className="w-8 h-8 mx-auto animate-spin text-cyan-400" />
              <p className="text-xs">Waiting for QR from {WHATSAPP_BOT_URL}...</p>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1 font-mono">
            <QrCode className="w-3.5 h-3.5 text-slate-400" />
            Status: {workerState.status}
          </span>
          <button
            type="button"
            onClick={async () => {
              const { token: tok } = getStoredAuth();
              setWorkerState({ status: "CONNECTING" });
              if (tok) {
                try {
                  const fresh = await api.whatsappRegenerate(tok);
                  setWorkerState(fresh);
                  if (fresh.qrDataUrl) setQrImageUrl(fresh.qrDataUrl);
                } catch {
                  // fall back to WS reconnect below
                }
              }
              setRefreshNonce((n) => n + 1);
            }}
            className="inline-flex items-center gap-1 text-cyan-300 hover:text-cyan-200 font-semibold"
          >
            <RefreshCw className="w-3 h-3" /> Regenerate QR
          </button>
        </div>
      </div>
    </div>
  );
};
