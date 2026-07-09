"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Download,
  Loader2,
  RefreshCw,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { getConnection } from "@/lib/api/connections";
import { tryLocalPair, checkBridgeHealth } from "@/lib/bridge-client";
import { ApiError, formatApiError } from "@/lib/api-client";
import type { PairStartResponse } from "@/lib/types/backend";

type Step = "connecting" | "install" | "connected";

const POLL_INTERVAL_MS = 3000;
const MAX_POLL_ATTEMPTS = 40;
const RATE_LIMIT_BACKOFF_MS = 8000;

/** Dedupe connection polling across Strict Mode remounts. */
let connectionPollInFlight: Promise<boolean> | null = null;

interface ConnectCursorModalProps {
  open: boolean;
  pairing: PairStartResponse | null;
  onClose: () => void;
  onConnected: () => void;
  onRetryConnect: () => Promise<void>;
}

type PlatformKind = "mac" | "windows" | "linux";

function detectPlatform(): PlatformKind {
  if (typeof navigator === "undefined") return "linux";
  const ua = navigator.userAgent.toLowerCase();
  if (ua.includes("mac")) return "mac";
  if (ua.includes("win")) return "windows";
  return "linux";
}

function installerForPlatform(
  pairing: PairStartResponse,
  platform: PlatformKind,
): { href: string; filename: string; label: string; hint: string } {
  switch (platform) {
    case "mac":
      return {
        href: pairing.bootstrap_command_url,
        filename: "Install-Prism-Bridge.command",
        label: "Download & Install",
        hint: "Double-click Install-Prism-Bridge.command in Downloads, then return here.",
      };
    case "windows":
      return {
        href: pairing.bootstrap_bat_url,
        filename: "Install-Prism-Bridge.bat",
        label: "Download & Install",
        hint: "Double-click Install-Prism-Bridge.bat in Downloads, then return here.",
      };
    default:
      return {
        href: pairing.bootstrap_sh_url,
        filename: "Install-Prism-Bridge.sh",
        label: "Download & Install",
        hint: "Open a terminal, run: bash ~/Downloads/Install-Prism-Bridge.sh — or double-click if your file manager allows.",
      };
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function ConnectCursorModal({
  open,
  pairing,
  onClose,
  onConnected,
  onRetryConnect,
}: ConnectCursorModalProps) {
  const [step, setStep] = useState<Step>("connecting");
  const [error, setError] = useState<string | null>(null);
  const [bridgeInstalled, setBridgeInstalled] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const attemptedRef = useRef(false);
  const pollingRef = useRef(false);
  const connectedNotifiedRef = useRef(false);
  const onConnectedRef = useRef(onConnected);
  onConnectedRef.current = onConnected;

  const notifyConnected = useCallback(() => {
    if (connectedNotifiedRef.current) return;
    connectedNotifiedRef.current = true;
    onConnectedRef.current();
  }, []);

  const fetchConnectionStatus = useCallback(async (): Promise<string | null> => {
    try {
      const detail = await getConnection("cursor");
      return detail.connection?.status ?? null;
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        await sleep(RATE_LIMIT_BACKOFF_MS);
        return null;
      }
      throw err;
    }
  }, []);

  const waitForConnected = useCallback(async (): Promise<boolean> => {
    if (connectionPollInFlight) {
      return connectionPollInFlight;
    }
    if (pollingRef.current) return false;
    pollingRef.current = true;

    const poll = (async () => {
      try {
        for (let i = 0; i < MAX_POLL_ATTEMPTS; i++) {
          const status = await fetchConnectionStatus();
          if (status === "connected") {
            setStep("connected");
            notifyConnected();
            return true;
          }
          await sleep(POLL_INTERVAL_MS);
        }
        return false;
      } finally {
        pollingRef.current = false;
        connectionPollInFlight = null;
      }
    })();

    connectionPollInFlight = poll;
    return poll;
  }, [fetchConnectionStatus, notifyConnected]);

  const attemptConnect = useCallback(async () => {
    if (!pairing) return;
    setError(null);
    setStep("connecting");

    const healthy = await checkBridgeHealth();
    setBridgeInstalled(healthy);

    if (healthy) {
      const result = await tryLocalPair(pairing.local_pair_url);
      if (result.ok || result.error?.includes("invalid or expired")) {
        const connected = await waitForConnected();
        if (connected) return;
        if (result.ok) return;
      }
      if (!result.ok) {
        const status = await fetchConnectionStatus();
        if (status === "connected" || status === "pending") {
          const connected = await waitForConnected();
          if (connected) return;
          return;
        }
        setError(result.error ?? "Pairing failed");
        setStep("install");
        return;
      }
      return;
    }

    const status = await fetchConnectionStatus();
    if (status === "connected" || status === "pending") {
      await waitForConnected();
      return;
    }
    setStep("install");
  }, [pairing, waitForConnected, fetchConnectionStatus]);

  const attemptConnectRef = useRef(attemptConnect);
  attemptConnectRef.current = attemptConnect;

  useEffect(() => {
    if (open && pairing) {
      setStep("connecting");
      setError(null);
      setSecondsLeft(pairing.expires_in_seconds);
      attemptedRef.current = false;
      pollingRef.current = false;
      connectedNotifiedRef.current = false;
      connectionPollInFlight = null;
    }
  }, [open, pairing?.pairing_code]);

  useEffect(() => {
    if (!open || !pairing) return;
    const id = setInterval(() => setSecondsLeft((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(id);
  }, [open, pairing]);

  useEffect(() => {
    if (!open || !pairing || attemptedRef.current) return;
    attemptedRef.current = true;
    void attemptConnectRef.current().catch((err) => {
      setError(formatApiError(err, "Could not connect"));
    });
  }, [open, pairing?.pairing_code]);

  // While on install step, poll for connection after user runs the installer
  useEffect(() => {
    if (!open || !pairing || step !== "install") return;
    const id = setInterval(() => {
      void (async () => {
        const healthy = await checkBridgeHealth();
        if (!healthy) return;
        const status = await fetchConnectionStatus();
        if (status === "connected") {
          setStep("connected");
          notifyConnected();
          return;
        }
        if (status === "pending" || healthy) {
          await tryLocalPair(pairing.local_pair_url);
          await waitForConnected();
        }
      })();
    }, POLL_INTERVAL_MS);
    return () => clearInterval(id);
  }, [open, pairing, step, fetchConnectionStatus, notifyConnected, waitForConnected]);

  if (!open || !pairing) return null;

  const expired = secondsLeft === 0;
  const platform = detectPlatform();
  const installer = installerForPlatform(pairing, platform);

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
          aria-label="Close"
        >
          <X className="h-4 w-4" />
        </button>

        <p className="font-mono text-[10px] uppercase tracking-wider text-prism-cyan/80">
          Connect Cursor
        </p>
        <h2 className="mt-2 font-display text-2xl font-semibold text-white">
          {step === "connected" ? "Cursor is connected" : "Connecting Cursor to Prism"}
        </h2>

        {step === "connecting" && (
          <div className="mt-8 flex flex-col items-center py-8 text-center">
            <Loader2 className="h-10 w-10 animate-spin text-prism-cyan/80" />
            <p className="mt-4 text-sm text-white/60">
              {bridgeInstalled
                ? "Finishing connection with Prism Bridge…"
                : "Looking for Prism Bridge on your computer…"}
            </p>
            {!expired && (
              <p className="mt-2 text-xs text-white/30">
                Session expires in {Math.floor(secondsLeft / 60)}:
                {(secondsLeft % 60).toString().padStart(2, "0")}
              </p>
            )}
          </div>
        )}

        {step === "install" && (
          <div className="mt-6 space-y-5">
            <p className="text-sm text-white/55">
              Download the installer below and run it once. It installs Bridge and connects
              your account. Add your project folder in the dashboard to sync.
            </p>

            <a href={installer.href} download={installer.filename}>
              <Button className="w-full bg-white text-void hover:bg-white/90">
                <Download className="mr-2 h-4 w-4" />
                {installer.label}
              </Button>
            </a>

            <p className="text-xs text-white/35">{installer.hint}</p>

            <p className="text-xs text-white/25">
              Waiting for installer to finish… this page will update when connected.
            </p>

            <Button
              onClick={() => void onRetryConnect()}
              disabled={expired}
              className="w-full glass text-white/80 hover:text-white"
            >
              <RefreshCw className="mr-2 h-4 w-4" />
              Retry connection
            </Button>

            {expired && (
              <p className="text-sm text-red-300/80 text-center">
                Session expired — close and click Connect again.
              </p>
            )}
          </div>
        )}

        {step === "connected" && (
          <div className="mt-8 flex flex-col items-center py-6 text-center">
            <CheckCircle2 className="h-10 w-10 text-emerald-300/90" />
            <p className="mt-4 text-sm text-white/60">
              Cursor is connected to Prism.
            </p>
            <ul className="mt-3 space-y-1 text-xs text-white/35 text-left">
              <li>✓ MCP tools active in Cursor</li>
              <li>✓ Workspace sync enabled (opens auto-index)</li>
              <li>✓ File changes tracked in real-time</li>
            </ul>
            <p className="mt-3 text-xs text-white/25">
              Restart Cursor once if Prism tools do not appear under MCP.
              On Windows, run Manage-Prism-Bridge from Connections to disconnect later.
            </p>
            <Button onClick={onClose} className="mt-6 bg-white text-void hover:bg-white/90">
              Done
            </Button>
          </div>
        )}

        {error && step !== "connected" && (
          <p className="mt-4 rounded-xl border border-amber-400/20 bg-amber-400/[0.06] px-4 py-3 text-sm text-amber-100/80">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}
