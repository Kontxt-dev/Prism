"use client";

import { useEffect, useState } from "react";
import { Activity, CheckCircle2, CircleAlert, XCircle } from "lucide-react";
import {
  getBridgeHealthDetailed,
  type BridgeHealthResponse,
} from "@/lib/bridge-client";

function StatusRow({
  label,
  ok,
  detail,
}: {
  label: string;
  ok: boolean | null;
  detail?: string;
}) {
  const Icon = ok === null ? CircleAlert : ok ? CheckCircle2 : XCircle;
  const color =
    ok === null ? "text-yellow-300/80" : ok ? "text-emerald-400/90" : "text-red-400/90";
  return (
    <div className="flex items-start gap-2 text-xs">
      <Icon className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${color}`} />
      <div>
        <span className="text-white/70">{label}</span>
        {detail ? <p className="text-white/40">{detail}</p> : null}
      </div>
    </div>
  );
}

export function CursorDiagnosticsPanel() {
  const [health, setHealth] = useState<BridgeHealthResponse | null>(null);
  const [reachable, setReachable] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      const h = await getBridgeHealthDetailed();
      if (cancelled) return;
      setHealth(h);
      setReachable(h !== null);
    };
    void load();
    const id = setInterval(load, 8000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  if (reachable === null) {
    return (
      <div className="glass rounded-xl p-4 animate-pulse">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Cursor diagnostics
        </p>
        <div className="mt-2 h-16 rounded bg-white/[0.04]" />
      </div>
    );
  }

  if (!reachable || !health) {
    return (
      <div className="glass rounded-xl p-4 border border-red-400/20">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-red-400/90" />
          <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
            Cursor diagnostics
          </p>
        </div>
        <p className="mt-2 text-sm text-red-300/90">
          Bridge daemon not running on this machine (127.0.0.1:3737).
        </p>
        <p className="mt-1 text-xs text-white/45">
          Install/reopen Bridge from Connections, then restart Cursor so hooks load.
        </p>
      </div>
    );
  }

  return (
    <div className="glass rounded-xl p-4 space-y-3">
      <div className="flex items-center gap-2">
        <Activity className="h-4 w-4 text-prism-cyan/80" />
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Cursor diagnostics (local Bridge)
        </p>
      </div>
      <StatusRow label="Daemon" ok={health.status === "ok"} detail={`v${health.bridge_version}`} />
      <StatusRow label="Paired" ok={health.paired} />
      <StatusRow label="Hooks installed" ok={health.hooks_installed} />
      <StatusRow label="MCP configured" ok={health.mcp_configured} detail={health.mcp_path} />
      <StatusRow
        label="Cursor live"
        ok={health.cursor_live ? true : health.hook_count > 0 ? false : null}
        detail={
          health.last_hook_at
            ? `Last hook: ${health.last_hook_name || "?"} at ${health.last_hook_at}`
            : "No hooks fired yet — open a folder in Cursor"
        }
      />
      {health.log_path ? (
        <p className="text-[10px] text-white/35 font-mono break-all">Log: {health.log_path}</p>
      ) : null}
      {health.hook_log_path ? (
        <p className="text-[10px] text-white/35 font-mono break-all">
          Hook log: {health.hook_log_path}
        </p>
      ) : null}
    </div>
  );
}
