"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, Download, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { BRIDGE_DOWNLOAD_URL } from "@/config/connectors";
import { getConnection } from "@/lib/api/connections";
import { formatApiError } from "@/lib/api-client";
import type { ConnectStartResponse } from "@/lib/types/backend";

type Step = "intro" | "download" | "waiting" | "connected";

interface ConnectCursorModalProps {
  open: boolean;
  pairing: ConnectStartResponse | null;
  onClose: () => void;
  onConnected: () => void;
}

export function ConnectCursorModal({
  open,
  pairing,
  onClose,
  onConnected,
}: ConnectCursorModalProps) {
  const [step, setStep] = useState<Step>("intro");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setStep("intro");
      setError(null);
    }
  }, [open, pairing?.device_token]);

  useEffect(() => {
    if (!open || step !== "waiting" || !pairing) return;

    let cancelled = false;
    const poll = async () => {
      try {
        const detail = await getConnection("cursor");
        if (cancelled) return;
        if (detail.connection?.status === "connected") {
          setStep("connected");
          onConnected();
        }
      } catch (err) {
        if (!cancelled) {
          setError(formatApiError(err, "Could not check connection status"));
        }
      }
    };

    void poll();
    const interval = window.setInterval(() => void poll(), 2500);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [open, step, pairing, onConnected]);

  if (!open || !pairing) return null;

  const bridgeUrl = pairing.bridge_url || `${BRIDGE_DOWNLOAD_URL}?token=${pairing.device_token}`;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <button
        type="button"
        className="absolute inset-0 bg-black/70 backdrop-blur-sm"
        onClick={onClose}
        aria-label="Close"
      />
      <div className="relative w-full max-w-lg rounded-2xl border border-white/[0.08] bg-void p-6 shadow-2xl sm:p-8">
        <button
          type="button"
          onClick={onClose}
          className="absolute right-4 top-4 rounded-lg p-1.5 text-white/35 hover:bg-white/[0.06] hover:text-white/70"
          aria-label="Close modal"
        >
          <X className="h-4 w-4" />
        </button>

        <p className="font-mono text-[10px] uppercase tracking-wider text-prism-cyan/80">
          Connect Cursor
        </p>
        <h2 className="mt-2 font-display text-2xl font-semibold text-white">
          {step === "connected" ? "Cursor is connected" : "Link Prism to Cursor"}
        </h2>

        {step === "intro" && (
          <div className="mt-6 space-y-4 text-sm text-white/55">
            <p>
              Prism Bridge runs on your machine, writes Cursor&apos;s MCP config, and keeps your
              workspace in sync with the cloud context hub.
            </p>
            <ol className="space-y-2 pl-4">
              <li>1. Download and open Prism Bridge</li>
              <li>2. Bridge pairs with your account automatically</li>
              <li>3. Restart Cursor once if prompted</li>
            </ol>
            <Button
              onClick={() => setStep("download")}
              className="mt-4 bg-white text-void hover:bg-white/90"
            >
              Continue
            </Button>
          </div>
        )}

        {step === "download" && (
          <div className="mt-6 space-y-4 text-sm text-white/55">
            <p>Download Bridge, then open it — it will use your pairing token automatically.</p>
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-4">
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
                Pairing token
              </p>
              <p className="mt-2 break-all font-mono text-xs text-white/70">
                {pairing.device_token}
              </p>
            </div>
            <div className="flex flex-wrap gap-3">
              <a href={bridgeUrl} target="_blank" rel="noreferrer">
                <Button className="bg-white text-void hover:bg-white/90">
                  <Download className="mr-2 h-4 w-4" />
                  Download Bridge
                </Button>
              </a>
              <Button
                onClick={() => setStep("waiting")}
                className="glass text-white/70 hover:text-white"
              >
                I opened Bridge
              </Button>
            </div>
          </div>
        )}

        {step === "waiting" && (
          <div className="mt-6 flex flex-col items-center py-6 text-center">
            <Loader2 className="h-8 w-8 animate-spin text-prism-cyan/80" />
            <p className="mt-4 text-sm text-white/55">
              Waiting for Bridge to connect…
            </p>
            <p className="mt-2 font-mono text-xs text-white/35">
              Keep Bridge open on this machine
            </p>
          </div>
        )}

        {step === "connected" && (
          <div className="mt-6 flex flex-col items-center py-6 text-center">
            <CheckCircle2 className="h-10 w-10 text-emerald-300/90" />
            <p className="mt-4 text-sm text-white/60">
              Cursor can now pull context from Prism via MCP.
            </p>
            <Button onClick={onClose} className="mt-6 bg-white text-void hover:bg-white/90">
              Done
            </Button>
          </div>
        )}

        {error && (
          <p className="mt-4 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}
