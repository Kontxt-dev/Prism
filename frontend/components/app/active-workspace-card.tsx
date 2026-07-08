"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { syncCursorWorkspace } from "@/lib/api/connections";
import { formatApiError } from "@/lib/api-client";
import {
  checkBridgeHealth,
  listBridgeRecentWorkspaces,
  pickBridgeWorkspace,
  syncBridgeWorkspace,
  type BridgeWorkspaceEntry,
} from "@/lib/bridge-client";
import type { ActiveWorkspace } from "@/lib/types/backend";
import { Button } from "@/components/ui/button";

interface Props {
  workspace: ActiveWorkspace | null;
  loading?: boolean;
  onSynced?: () => void;
}

function IndexStatusBadge({ status }: { status: string | null }) {
  if (!status) return null;

  const map: Record<string, { label: string; color: string }> = {
    pending: { label: "Pending", color: "text-white/40" },
    indexing_fast: { label: "Indexing files…", color: "text-yellow-300/80" },
    indexing: { label: "Indexing files…", color: "text-yellow-300/80" },
    ready_fast: { label: "Ready", color: "text-prism-cyan/80" },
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

function IndexHelpText({
  status,
  fileCount,
  indexError,
}: {
  status: string | null;
  fileCount: number;
  indexError?: string | null;
}) {
  if (!status) return null;

  if (status === "failed" && indexError) {
    return (
      <p className="mt-2 text-xs text-red-400/80">
        Indexing failed: {indexError}
      </p>
    );
  }

  if (["indexing_fast", "indexing", "indexing_deep"].includes(status)) {
    return (
      <p className="mt-2 text-xs text-white/45">
        Prism Bridge is uploading your project files in the background. This usually
        finishes in under a minute — keep Cursor connected.
      </p>
    );
  }

  if ((status === "ready_fast" || status === "ready") && fileCount === 0) {
    return (
      <p className="mt-2 text-xs text-amber-300/70">
        Project synced, but no files were indexed yet. Open the project in Cursor or
        click Sync again with Bridge connected.
      </p>
    );
  }

  return null;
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

function WorkspacePicker({ onSynced }: { onSynced?: () => void }) {
  const [bridgeReady, setBridgeReady] = useState<boolean | null>(null);
  const [query, setQuery] = useState("");
  const [projects, setProjects] = useState<BridgeWorkspaceEntry[]>([]);
  const [loadingProjects, setLoadingProjects] = useState(false);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [manualPath, setManualPath] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [showManual, setShowManual] = useState(false);

  const loadProjects = useCallback(async (search: string) => {
    setLoadingProjects(true);
    setError(null);
    try {
      const result = await listBridgeRecentWorkspaces(search);
      setProjects(result.workspaces ?? []);
    } catch (err) {
      setProjects([]);
      setError(formatApiError(err, "Could not load recent projects"));
    } finally {
      setLoadingProjects(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void checkBridgeHealth().then((ok) => {
      if (!cancelled) {
        setBridgeReady(ok);
        if (ok) {
          void loadProjects("");
        }
      }
    });
    return () => {
      cancelled = true;
    };
  }, [loadProjects]);

  useEffect(() => {
    if (!bridgeReady) return;
    const id = setTimeout(() => {
      void loadProjects(query);
    }, 250);
    return () => clearTimeout(id);
  }, [bridgeReady, query, loadProjects]);

  const activePath = selectedPath ?? (manualPath.trim() || null);

  async function handleSync(path: string) {
    setSyncing(true);
    setError(null);
    setSuccess(null);
    try {
      if (bridgeReady) {
        const result = await syncBridgeWorkspace(path);
        setSuccess(result.message);
      } else {
        const result = await syncCursorWorkspace(path);
        setSuccess(result.message);
      }
      onSynced?.();
    } catch (err) {
      setError(formatApiError(err, "Could not sync workspace"));
    } finally {
      setSyncing(false);
    }
  }

  async function handleBrowse() {
    setPicking(true);
    setError(null);
    try {
      const path = await pickBridgeWorkspace();
      if (path) {
        setSelectedPath(path);
        setManualPath(path);
      }
    } catch (err) {
      setError(formatApiError(err, "Could not open folder picker"));
    } finally {
      setPicking(false);
    }
  }

  if (bridgeReady === null) {
    return <p className="mt-4 text-sm text-white/40">Checking local bridge…</p>;
  }

  if (!bridgeReady) {
    return (
      <div className="mt-4 space-y-3">
        <p className="text-sm text-amber-300/80">
          Local bridge is not reachable on this machine. Open Prism in the browser on the same PC
          where Cursor and the bridge are installed, or paste the path below.
        </p>
        <ManualPathFallback
          manualPath={manualPath}
          setManualPath={setManualPath}
          syncing={syncing}
          error={error}
          success={success}
          onSync={() => activePath && void handleSync(activePath)}
        />
      </div>
    );
  }

  return (
    <div className="mt-4 space-y-4">
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          onClick={() => void handleBrowse()}
          disabled={picking || syncing}
          className="bg-white text-void hover:bg-white/90"
        >
          {picking ? "Choose folder…" : "Browse folder…"}
        </Button>
        <Button
          type="button"
          onClick={() => setShowManual((v) => !v)}
          className="border border-white/15 bg-transparent text-white/70 hover:bg-white/[0.04]"
        >
          {showManual ? "Hide manual path" : "Enter path manually"}
        </Button>
      </div>

      <label className="block">
        <span className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Search recent Cursor projects
        </span>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Filter by name or path…"
          className="mt-2 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-sm text-white placeholder:text-white/25 focus:border-prism-cyan/40 focus:outline-none"
        />
      </label>

      <div className="max-h-52 overflow-y-auto rounded-xl border border-white/[0.06] bg-white/[0.02]">
        {loadingProjects ? (
          <p className="px-4 py-3 text-sm text-white/40">Loading projects…</p>
        ) : projects.length === 0 ? (
          <p className="px-4 py-3 text-sm text-white/40">
            No recent Cursor projects found. Use Browse folder or enter a path manually.
          </p>
        ) : (
          <ul className="divide-y divide-white/[0.05]">
            {projects.map((project) => {
              const selected = selectedPath === project.path;
              return (
                <li key={project.path}>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedPath(project.path);
                      setManualPath(project.path);
                    }}
                    className={`w-full px-4 py-3 text-left transition hover:bg-white/[0.04] ${
                      selected ? "bg-prism-cyan/[0.08]" : ""
                    }`}
                  >
                    <p className="text-sm font-medium text-white/85">{project.name}</p>
                    <p className="mt-0.5 truncate font-mono text-[10px] text-white/35">
                      {project.path}
                    </p>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {showManual && (
        <ManualPathFallback
          manualPath={manualPath}
          setManualPath={(path) => {
            setManualPath(path);
            setSelectedPath(path.trim() || null);
          }}
          syncing={syncing}
          error={null}
          success={null}
          onSync={() => {}}
          inputOnly
        />
      )}

      {error && <p className="text-sm text-red-400/90">{error}</p>}
      {success && <p className="text-sm text-emerald-400/90">{success}</p>}

      <Button
        type="button"
        disabled={syncing || !activePath}
        onClick={() => activePath && void handleSync(activePath)}
        className="bg-white text-void hover:bg-white/90"
      >
        {syncing ? "Syncing…" : "Sync selected project"}
      </Button>
    </div>
  );
}

function ManualPathFallback({
  manualPath,
  setManualPath,
  syncing,
  error,
  success,
  onSync,
  inputOnly = false,
}: {
  manualPath: string;
  setManualPath: (v: string) => void;
  syncing: boolean;
  error: string | null;
  success: string | null;
  onSync: () => void;
  inputOnly?: boolean;
}) {
  return (
    <div className="space-y-3">
      <label className="block">
        <span className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Project folder path
        </span>
        <input
          type="text"
          value={manualPath}
          onChange={(e) => setManualPath(e.target.value)}
          placeholder="C:\Users\you\projects\my-app"
          className="mt-2 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 font-mono text-sm text-white placeholder:text-white/25 focus:border-prism-cyan/40 focus:outline-none"
        />
      </label>
      {!inputOnly && error && <p className="text-sm text-red-400/90">{error}</p>}
      {!inputOnly && success && <p className="text-sm text-emerald-400/90">{success}</p>}
      {!inputOnly && (
        <Button
          type="button"
          disabled={syncing || !manualPath.trim()}
          onClick={onSync}
          className="bg-white text-void hover:bg-white/90"
        >
          {syncing ? "Syncing…" : "Sync workspace"}
        </Button>
      )}
    </div>
  );
}

export function ActiveWorkspaceCard({ workspace, loading, onSynced }: Props) {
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
        <WorkspacePicker onSynced={onSynced} />
      </div>
    );
  }

  const isIndexing = workspace.index_status
    ? ["indexing_fast", "indexing", "indexing_deep"].includes(workspace.index_status)
    : false;
  const showProgress =
    isIndexing && workspace.deep_scan_progress != null && workspace.deep_scan_progress > 0;

  const displayPath = workspace.host_root_path ?? workspace.root_path ?? "";
  const dirName = displayPath.split(/[/\\]/).filter(Boolean).pop() ?? displayPath;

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

      <IndexHelpText
        status={workspace.index_status}
        fileCount={workspace.file_count}
        indexError={workspace.index_error}
      />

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
