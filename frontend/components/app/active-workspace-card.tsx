"use client";

import Link from "next/link";
import { useState } from "react";
import { RefreshCw } from "lucide-react";
import {
  IndexHelpText,
  IndexProgressBar,
  IndexStatusBadge,
  isIndexingStatus,
} from "@/components/app/index-status-ui";
import { WorkspacePicker } from "@/components/app/workspace-picker";
import type { ActiveWorkspace } from "@/lib/types/backend";
import { Button } from "@/components/ui/button";

interface Props {
  workspace: ActiveWorkspace | null;
  loading?: boolean;
  onSynced?: () => void;
}

export function ActiveWorkspaceCard({ workspace, loading, onSynced }: Props) {
  const [showResync, setShowResync] = useState(false);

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
          Cursor is connected — pick a recent project, browse your folders, or enter a path to sync
          with Prism.
        </p>
        <WorkspacePicker mode="sync" onSuccess={onSynced} />
      </div>
    );
  }

  const indexing = isIndexingStatus(workspace.index_status);
  const showProgress =
    indexing &&
    workspace.deep_scan_progress != null &&
    workspace.deep_scan_progress > 0;

  const displayPath = workspace.host_root_path ?? workspace.root_path ?? "";
  const dirName = displayPath.split(/[/\\]/).filter(Boolean).pop() ?? displayPath;

  return (
    <div className="glass-strong rounded-2xl p-6">
      <div className="flex items-start justify-between gap-3">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Active workspace
        </p>
        <div className="flex items-center gap-2">
          {workspace.workspace_live ? (
            <span className="rounded-md bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300/90">
              Live from Cursor
            </span>
          ) : (
            <span className="rounded-md bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] text-amber-200/90">
              {workspace.workspace_source === "cursor_live" ? "Cursor idle" : "Manual / cached"}
            </span>
          )}
          <IndexStatusBadge status={workspace.index_status} />
        </div>
      </div>

      {!workspace.workspace_live && (
        <p className="mt-2 text-xs text-amber-200/80">
          Prism does not see Cursor activity right now. Open this project in Cursor (restart Cursor
          once after connecting Bridge) or use Switch project to sync manually.
        </p>
      )}

      <p className="mt-3 font-display text-lg font-semibold text-white truncate" title={displayPath}>
        {workspace.project_name ?? dirName}
      </p>

      {displayPath && (
        <p className="mt-1 font-mono text-[10px] text-white/30 truncate" title={displayPath}>
          {displayPath}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-white/40">
        <span className="rounded-md bg-white/[0.04] px-2 py-0.5 font-mono">
          {workspace.file_count.toLocaleString()} files indexed
        </span>
        {workspace.last_synced_at && (
          <span>Last sync {new Date(workspace.last_synced_at).toLocaleString()}</span>
        )}
      </div>

      <IndexHelpText
        status={workspace.index_status}
        fileCount={workspace.file_count}
        indexError={workspace.index_error}
      />

      {showProgress && <IndexProgressBar progress={workspace.deep_scan_progress!} />}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Link
          href="/app/projects"
          className="text-sm text-prism-cyan/80 hover:text-prism-cyan"
        >
          View all projects →
        </Link>
        <Button
          type="button"
          onClick={() => setShowResync((v) => !v)}
          className="h-8 gap-1.5 px-2 text-xs text-white/45 hover:bg-white/[0.04] hover:text-white/70"
        >
          <RefreshCw className="h-3 w-3" />
          {showResync ? "Hide sync" : "Switch project"}
        </Button>
      </div>

      {showResync && (
        <div className="mt-4 border-t border-white/[0.06] pt-4">
          <WorkspacePicker mode="sync" onSuccess={() => { onSynced?.(); setShowResync(false); }} />
        </div>
      )}
    </div>
  );
}
