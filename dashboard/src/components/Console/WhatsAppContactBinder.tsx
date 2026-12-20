import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Link2, RefreshCw, Smartphone, UserPlus } from "lucide-react";
import { api } from "../../api/client";
import type { DriverSummary } from "../../api/types";

interface WhatsAppContactBinderProps {
  token: string;
  drivers?: DriverSummary[];
  onBound?: () => void;
}

export const WhatsAppContactBinder: React.FC<WhatsAppContactBinderProps> = ({
  token,
  drivers = [],
  onBound,
}) => {
  const [waStatus, setWaStatus] = useState<string>("CHECKING");
  const [linkedPhone, setLinkedPhone] = useState<string | null>(null);
  const [unregistered, setUnregistered] = useState<
    Array<{ jid: string; pushName?: string; text?: string; receivedAt?: string }>
  >([]);
  const [selectedUserId, setSelectedUserId] = useState<number>(drivers[0]?.id ?? 1);
  const [targetInput, setTargetInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const loadWaStatus = useCallback(async () => {
    try {
      const st = await api.whatsappStatus(token);
      setWaStatus(st.status || "DISCONNECTED");
      setLinkedPhone(st.phone || st.jid || null);
      const raw = (st as { recentUnregisteredSenders?: typeof unregistered }).recentUnregisteredSenders;
      setUnregistered(Array.isArray(raw) ? raw : []);
    } catch {
      setWaStatus("OFFLINE");
    }
  }, [token]);

  useEffect(() => {
    void loadWaStatus();
    const id = window.setInterval(() => void loadWaStatus(), 5000);
    return () => clearInterval(id);
  }, [loadWaStatus]);

  useEffect(() => {
    if (drivers.length > 0 && !drivers.some((d) => d.id === selectedUserId) && selectedUserId !== 1) {
      setSelectedUserId(drivers[0].id);
    }
  }, [drivers, selectedUserId]);

  const handleBind = async (target: string, userIdOverride?: number) => {
    const clean = target.trim();
    if (!clean) return;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.whatsappBindContact(token, userIdOverride ?? selectedUserId, clean);
      setFeedback(`Linked ${res.bound_target} → ${res.user_name} (${res.role}). Bot replies active!`);
      setTargetInput("");
      await loadWaStatus();
      onBound?.();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Failed to bind WhatsApp contact.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-xl border border-[#3A4268] bg-obsidian p-4 space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Smartphone className="w-4 h-4 text-[#00D4AA]" />
          <span className="font-semibold text-white">
            Live WhatsApp Contact &amp; @lid Linker
          </span>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
              waStatus === "CONNECTED"
                ? "bg-[#22C55E]/20 text-[#22C55E]"
                : waStatus === "QR_READY"
                  ? "bg-amber-500/20 text-amber-300"
                  : "bg-slate-700 text-slate-300"
            }`}
          >
            {waStatus}
            {linkedPhone ? ` · ${linkedPhone}` : ""}
          </span>
        </div>

        <button
          type="button"
          onClick={() => void loadWaStatus()}
          className="inline-flex items-center gap-1 text-[11px] text-[#00D4AA] hover:underline"
        >
          <RefreshCw className="w-3 h-3" /> Refresh
        </button>
      </div>

      <p className="text-[11px] text-[#9BA3C7]">
        In WhatsApp <strong>Message Yourself</strong> ({linkedPhone || "linked device"}), send{" "}
        <code className="text-white">HELP</code>, <code className="text-white">FLEET</code>, or{" "}
        <code className="text-white">1</code> for Manager replies. To allow another phone or driver{" "}
        <code className="text-white">@lid</code>, bind it below:
      </p>

      <div className="flex flex-wrap items-center gap-2">
        <select
          value={selectedUserId}
          onChange={(e) => setSelectedUserId(Number(e.target.value))}
          className="rounded-lg border border-[#3A4268] bg-surface px-2.5 py-1.5 text-slate-100"
        >
          <option value={1}>Meera Nair (MANAGER)</option>
          {drivers.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name} (DRIVER)
            </option>
          ))}
        </select>

        <input
          type="text"
          value={targetInput}
          onChange={(e) => setTargetInput(e.target.value)}
          placeholder="+9198XXXXXXXX or @lid JID"
          className="flex-1 min-w-[180px] rounded-lg border border-[#3A4268] bg-surface px-2.5 py-1.5 text-slate-100 font-mono"
        />

        <button
          type="button"
          disabled={busy || !targetInput.trim()}
          onClick={() => void handleBind(targetInput)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#00D4AA] text-black font-bold px-3 py-1.5 disabled:opacity-50"
        >
          <Link2 className="w-3.5 h-3.5" />
          <span>{busy ? "Binding..." : "Bind & Whitelist"}</span>
        </button>
      </div>

      {feedback && (
        <div className="rounded-lg border border-[#00D4AA]/40 bg-[#00D4AA]/10 px-3 py-2 text-[11px] text-[#00D4AA] flex items-center gap-1.5">
          <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {unregistered.length > 0 && (
        <div className="pt-2 border-t border-[#3A4268] space-y-1.5">
          <div className="text-[11px] font-semibold text-amber-300 flex items-center gap-1.5">
            <UserPlus className="w-3.5 h-3.5" />
            <span>Recent Incoming WhatsApp Senders Pending Link ({unregistered.length}):</span>
          </div>
          <div className="space-y-1 max-h-36 overflow-y-auto">
            {unregistered.map((u) => (
              <div
                key={u.jid}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#3A4268] bg-surface px-2.5 py-1.5 text-[11px]"
              >
                <div className="min-w-0">
                  <span className="font-semibold text-white">{u.pushName || "Contact"}</span>{" "}
                  <code className="text-cyan-300">{u.jid}</code>
                  {u.text && (
                    <span className="text-[#9BA3C7] ml-2 truncate">"{u.text}"</span>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleBind(u.jid, 1)}
                    className="rounded bg-[#00D4AA]/20 border border-[#00D4AA]/40 px-2 py-0.5 text-[10px] font-semibold text-[#00D4AA] hover:bg-[#00D4AA]/30"
                  >
                    Approve as Manager
                  </button>
                  {drivers[0] && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleBind(u.jid, drivers[0].id)}
                      className="rounded bg-indigo-500/20 border border-indigo-400/40 px-2 py-0.5 text-[10px] font-semibold text-indigo-200 hover:bg-indigo-500/30"
                    >
                      Approve as {drivers[0].name.split(" ")[0]}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
