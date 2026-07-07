"use client";

import Link from "next/link";
import type { ActiveWorkspace } from "@/lib/types/backend";

interface Props {
  workspace: ActiveWorkspace | null;
  loading?: boolean;
}

function IndexStatusBadge({ status }: { status: string | null }) {
  if (!status) return null;

  const map: Record<string, { label: string; color: string }> = {
    pending: { label: "Pending", color: "text-white/40" },
    indexing_fast: { label: "Scanning…", color: "text-yellow-300/80" },
    indexing: { label: "Scanning…", color: "text-yellow-300/80" },
    ready_fast: { label: "Indexed (fast)", color: "text-prism-cyan/80" },
    indexing_deep: { label: "Deep indexing…", color: "text-yellow-300/80" },
    ready: { label: "Fully indexed", color: "text-emerald-400/90" },
    failed: { label: "Index failed", color: "text-red-400/80" },
  };

  const info = map[status] ?? { label: status, color: "text-white/40" };
  return (
    <span className={`font-mono text-[10px] uppercase tracking-wider ${info.color}`}>
      {info.label}
    </span>
  );
}

function ProgressBar({ progress }: { progress: number }) {
  const pct = Math.round(progress * 100);
  return (
    <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-white/[0.06]">
      <div
        className="h-full rounded-full bg-prism-cyan/60 transition-all duration-500"
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

export function ActiveWorkspaceCard({ workspace, loading }: Props) {
  if (loading) {
    return (
      <div className="glass-strong rounded-2xl p-6 animate-pulse">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Active workspace</p>
        <div className="mt-3 h-4 w-40 rounded bg-white/[0.06]" />
        <div className="mt-2 h-3 w-24 rounded bg-white/[0.04]" />
      </div>
    );
  }

  if (!workspace?.connected) {
    return (
      <div className="glass-strong rounded-2xl p-6">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Active workspace</p>
        <p className="mt-3 text-sm text-white/40">No Cursor connection</p>
        <Link
          href="/app/connections"
          className="mt-3 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan"
        >
          Connect Cursor →
        </Link>
      </div>
    );
  }

  if (!workspace.project_id) {
    return (
      <div className="glass-strong rounded-2xl p-6">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Active workspace</p>
        <p className="mt-3 text-sm text-white/55">
          Cursor connected — pick your project folder during install, run{" "}
          <code className="text-white/45">prism-bridge pick-workspace</code> (Windows) or{" "}
          <code className="text-white/45">prism-bridge sync-workspace --path &quot;…&quot;</code>,
          or ask Cursor to call the <code className="text-white/45">prism_sync_workspace</code> MCP tool.
        </p>
      </div>
    );
  }

  const isIndexing = workspace.index_status
    ? ["indexing_fast", "indexing", "indexing_deep"].includes(workspace.index_status)
    : false;
  const showProgress =
    isIndexing && workspace.deep_scan_progress != null && workspace.deep_scan_progress > 0;

  const displayPath = workspace.host_root_path ?? workspace.root_path ?? "";
  const dirName = displayPath.split("/").filter(Boolean).pop() ?? displayPath;

  return (
    <div className="glass-strong rounded-2xl p-6">
      <div className="flex items-start justify-between gap-3">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Active workspace
        </p>
        <IndexStatusBadge status={workspace.index_status} />
      </div>

      <p className="mt-3 font-display text-lg font-semibold text-white truncate" title={displayPath}>
        {workspace.project_name ?? dirName}
      </p>

      {displayPath && (
        <p className="mt-1 font-mono text-[10px] text-white/30 truncate" title={displayPath}>
          {displayPath}
        </p>
      )}

      <div className="mt-3 flex items-center gap-4 text-xs text-white/40">
        <span>{workspace.file_count} files</span>
        {workspace.last_synced_at && (
          <span>synced {new Date(workspace.last_synced_at).toLocaleTimeString()}</span>
        )}
      </div>

      {showProgress && (
        <ProgressBar progress={workspace.deep_scan_progress!} />
      )}

      <Link
        href="/app/projects"
        className="mt-4 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan"
      >
        View project →
      </Link>
    </div>
  );
}
