"use client";

import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Copy, Loader2, RefreshCw, Terminal, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getConnection } from "@/lib/api/connections";
import { formatApiError } from "@/lib/api-client";
import type { PairStartResponse } from "@/lib/types/backend";

type Step = "code" | "waiting" | "connected";

interface ConnectCursorModalProps {
  open: boolean;
  pairing: PairStartResponse | null;
  onClose: () => void;
  onConnected: () => void;
}

export function ConnectCursorModal({
  open,
  pairing,
  onClose,
  onConnected,
}: ConnectCursorModalProps) {
  const [step, setStep] = useState<Step>("code");
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);

  // Reset on open
  useEffect(() => {
    if (open && pairing) {
      setStep("code");
      setError(null);
      setCopied(false);
      setSecondsLeft(pairing.expires_in_seconds);
    }
  }, [open, pairing]);

  // Countdown
  useEffect(() => {
    if (!open || !pairing) return;
    const id = setInterval(() => {
      setSecondsLeft((s) => Math.max(0, s - 1));
    }, 1000);
    return () => clearInterval(id);
  }, [open, pairing]);

  // Poll for connection when waiting
  useEffect(() => {
    if (!open || step !== "waiting") return;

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
        if (!cancelled) setError(formatApiError(err, "Could not check connection status"));
      }
    };

    void poll();
    const id = window.setInterval(() => void poll(), 2500);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [open, step, onConnected]);

  if (!open || !pairing) return null;

  const code = pairing.pairing_code; // e.g. "ABCD-1234"
  const mins = Math.floor(secondsLeft / 60);
  const secs = secondsLeft % 60;
  const expired = secondsLeft === 0;

  const copyCode = async () => {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  // CLI install snippets
  const apiUrl = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
  const loginCmd = `prism-bridge login ${code} --api-url ${apiUrl}`;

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

        {/* ── Step: show code ───────────────────────────────────────────── */}
        {step === "code" && (
          <div className="mt-6 space-y-5">
            <p className="text-sm text-white/55">
              Run the Prism Bridge CLI and enter this code. Bridge will write your Cursor MCP
              config automatically.
            </p>

            {/* Pairing code display */}
            <div className="flex items-center justify-between rounded-xl border border-prism-cyan/30 bg-prism-cyan/[0.06] px-5 py-4">
              <span className="font-mono text-3xl font-bold tracking-[0.25em] text-white">
                {code}
              </span>
              <button
                type="button"
                onClick={() => void copyCode()}
                className="ml-4 rounded-lg p-2 text-white/40 hover:bg-white/[0.06] hover:text-white/70"
                title="Copy code"
              >
                {copied ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                ) : (
                  <Copy className="h-4 w-4" />
                )}
              </button>
            </div>

            {/* Expiry */}
            {expired ? (
              <p className="text-sm text-red-300/80">Code expired — close and try again.</p>
            ) : (
              <p className="text-xs text-white/35">
                Expires in {mins}:{secs.toString().padStart(2, "0")}
              </p>
            )}

            {/* CLI snippet */}
            <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-4">
              <p className="mb-2 flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-white/30">
                <Terminal className="h-3 w-3" />
                Terminal
              </p>
              <pre className="overflow-x-auto font-mono text-xs text-white/60">
                {loginCmd}
              </pre>
            </div>

            <div className="flex items-center gap-3 pt-1">
              <Button
                onClick={() => setStep("waiting")}
                disabled={expired}
                className="bg-white text-void hover:bg-white/90"
              >
                I ran the command
              </Button>
            <Button
              onClick={onClose}
              className="text-white/40 hover:text-white/60"
            >
              Cancel
            </Button>
            </div>
          </div>
        )}

        {/* ── Step: waiting ─────────────────────────────────────────────── */}
        {step === "waiting" && (
          <div className="mt-8 flex flex-col items-center py-6 text-center">
            <Loader2 className="h-8 w-8 animate-spin text-prism-cyan/80" />
            <p className="mt-4 text-sm text-white/55">Waiting for Bridge to connect…</p>
            <p className="mt-2 font-mono text-xs text-white/35">
              Keep the terminal open on this machine
            </p>
            <button
              type="button"
              onClick={() => setStep("code")}
              className="mt-6 flex items-center gap-1.5 text-xs text-white/30 hover:text-white/50"
            >
              <RefreshCw className="h-3 w-3" />
              Back to code
            </button>
          </div>
        )}

        {/* ── Step: connected ───────────────────────────────────────────── */}
        {step === "connected" && (
          <div className="mt-8 flex flex-col items-center py-6 text-center">
            <CheckCircle2 className="h-10 w-10 text-emerald-300/90" />
            <p className="mt-4 text-sm text-white/60">
              Cursor can now pull context from Prism via MCP.
            </p>
            <p className="mt-1 text-xs text-white/30">
              Restart Cursor once if tools don't appear immediately.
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
