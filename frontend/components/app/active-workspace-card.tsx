"use client";

import Link from "next/link";
import { useState } from "react";
import { RefreshCw } from "lucide-react";
import {
  IndexHelpText,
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
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Active project</p>
        <div className="mt-3 h-4 w-40 rounded bg-white/[0.06]" />
        <div className="mt-2 h-3 w-24 rounded bg-white/[0.04]" />
      </div>
    );
  }

  if (!workspace?.connected) {
    return (
      <div className="glass-strong rounded-2xl p-6">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Active project</p>
        <p className="mt-3 text-sm text-white/40">Bridge not connected</p>
        <Link
          href="/app/connections"
          className="mt-3 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan"
        >
          Connect Bridge →
        </Link>
      </div>
    );
  }

  if (!workspace.project_id) {
    return (
      <div className="glass-strong rounded-2xl p-6">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Active project</p>
        <p className="mt-3 text-sm text-white/55">
          Bridge is connected — pick a folder to index and use for prompt generation.
        </p>
        <WorkspacePicker mode="sync" onSuccess={onSynced} />
      </div>
    );
  }

  const indexing = isIndexingStatus(workspace.index_status);
  const displayPath = workspace.host_root_path ?? workspace.root_path ?? "";
  const dirName = displayPath.split(/[/\\]/).filter(Boolean).pop() ?? displayPath;

  return (
    <div className="glass-strong rounded-2xl p-6">
      <div className="flex items-start justify-between gap-3">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Active project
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

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-white/40">
        <span className="rounded-md bg-white/[0.04] px-2 py-0.5 font-mono">
          {workspace.file_count.toLocaleString()} files indexed
        </span>
        {workspace.last_synced_at && (
          <span>Last sync {new Date(workspace.last_synced_at).toLocaleString()}</span>
        )}
        {workspace.workspace_source && (
          <span className="font-mono text-[10px] text-white/30">
            via {workspace.workspace_source}
          </span>
        )}
      </div>

      <IndexHelpText
        status={workspace.index_status}
        fileCount={workspace.file_count}
        indexError={workspace.index_error}
      />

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
          {showResync ? "Hide sync" : indexing ? "Switch project" : "Switch project"}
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
