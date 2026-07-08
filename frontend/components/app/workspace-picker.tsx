"use client";

import { useCallback, useEffect, useState } from "react";
import { syncCursorWorkspace } from "@/lib/api/connections";
import { connectProject } from "@/lib/api/registry";
import { formatApiError } from "@/lib/api-client";
import {
  checkBridgeHealth,
  listBridgeRecentWorkspaces,
  pickBridgeWorkspace,
  syncBridgeWorkspace,
  type BridgeWorkspaceEntry,
} from "@/lib/bridge-client";
import { Button } from "@/components/ui/button";

export type WorkspacePickerMode = "sync" | "connect";

interface Props {
  mode?: WorkspacePickerMode;
  onSuccess?: () => void;
  /** Optional override for the primary action label */
  submitLabel?: string;
}

function basenameFromPath(path: string): string {
  const parts = path.split(/[/\\]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

function ManualPathInput({
  manualPath,
  setManualPath,
  onPathChange,
}: {
  manualPath: string;
  setManualPath: (v: string) => void;
  onPathChange?: (path: string) => void;
}) {
  return (
    <label className="block">
      <span className="font-mono text-[10px] uppercase tracking-wider text-white/35">
        Project folder path
      </span>
      <input
        type="text"
        value={manualPath}
        onChange={(e) => {
          setManualPath(e.target.value);
          onPathChange?.(e.target.value);
        }}
        placeholder="C:\Users\you\projects\my-app"
        className="mt-2 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 font-mono text-sm text-white placeholder:text-white/25 focus:border-prism-cyan/40 focus:outline-none"
      />
    </label>
  );
}

export function WorkspacePicker({
  mode = "sync",
  onSuccess,
  submitLabel,
}: Props) {
  const [bridgeReady, setBridgeReady] = useState<boolean | null>(null);
  const [query, setQuery] = useState("");
  const [projects, setProjects] = useState<BridgeWorkspaceEntry[]>([]);
  const [loadingProjects, setLoadingProjects] = useState(false);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [manualPath, setManualPath] = useState("");
  const [projectName, setProjectName] = useState("");
  const [busy, setBusy] = useState(false);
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
        if (ok) void loadProjects("");
      }
    });
    return () => {
      cancelled = true;
    };
  }, [loadProjects]);

  useEffect(() => {
    if (!bridgeReady) return;
    const id = setTimeout(() => void loadProjects(query), 250);
    return () => clearTimeout(id);
  }, [bridgeReady, query, loadProjects]);

  const activePath = selectedPath ?? (manualPath.trim() || null);
  const derivedName =
    projectName.trim() ||
    selectedName ||
    (activePath ? basenameFromPath(activePath) : "");

  async function handleSubmit(path: string, name: string) {
    setBusy(true);
    setError(null);
    setSuccess(null);
    try {
      if (mode === "sync" || bridgeReady) {
        if (bridgeReady) {
          const result = await syncBridgeWorkspace(path);
          setSuccess(result.message);
        } else {
          const result = await syncCursorWorkspace(path);
          setSuccess(result.message);
        }
      } else {
        await connectProject({
          name: name || basenameFromPath(path),
          root_path: path,
        });
        setSuccess("Project connected — indexing started.");
      }
      onSuccess?.();
    } catch (err) {
      setError(formatApiError(err, mode === "connect" ? "Could not connect project" : "Could not sync workspace"));
    } finally {
      setBusy(false);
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
        setSelectedName(basenameFromPath(path));
        if (!projectName.trim()) {
          setProjectName(basenameFromPath(path));
        }
      }
    } catch (err) {
      setError(formatApiError(err, "Could not open folder picker"));
    } finally {
      setPicking(false);
    }
  }

  const primaryLabel =
    submitLabel ??
    (mode === "connect"
      ? busy
        ? "Connecting…"
        : "Connect & index"
      : busy
        ? "Syncing…"
        : "Sync selected project");

  if (bridgeReady === null) {
    return <p className="text-sm text-white/40">Checking local bridge…</p>;
  }

  if (!bridgeReady && mode === "sync") {
    return (
      <div className="space-y-3">
        <p className="text-sm text-amber-300/80">
          Local bridge is not reachable on this machine. Open Prism in the browser on the same PC
          where Cursor and the bridge are installed, or paste the path below.
        </p>
        <ManualPathInput manualPath={manualPath} setManualPath={setManualPath} />
        {error && <p className="text-sm text-red-400/90">{error}</p>}
        {success && <p className="text-sm text-emerald-400/90">{success}</p>}
        <Button
          type="button"
          disabled={busy || !manualPath.trim()}
          onClick={() => void handleSubmit(manualPath.trim(), derivedName)}
          className="bg-white text-void hover:bg-white/90"
        >
          {busy ? "Syncing…" : "Sync workspace"}
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {bridgeReady && (
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            onClick={() => void handleBrowse()}
            disabled={picking || busy}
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
      )}

      {mode === "connect" && (
        <label className="block">
          <span className="font-mono text-[10px] uppercase tracking-wider text-white/35">
            Display name
          </span>
          <input
            type="text"
            value={projectName}
            onChange={(e) => setProjectName(e.target.value)}
            placeholder="my-app"
            className="mt-2 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-sm text-white placeholder:text-white/25 focus:border-prism-cyan/40 focus:outline-none"
          />
        </label>
      )}

      {bridgeReady && (
        <>
          <label className="block">
            <span className="font-mono text-[10px] uppercase tracking-wider text-white/35">
              Recent Cursor projects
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
                          setSelectedName(project.name);
                          if (!projectName.trim()) {
                            setProjectName(project.name);
                          }
                        }}
                        className={`w-full px-4 py-3 text-left transition hover:bg-white/[0.04] ${
                          selected ? "bg-prism-cyan/[0.08] ring-1 ring-inset ring-prism-cyan/20" : ""
                        }`}
                      >
                        <p className="text-sm font-medium text-white/85">{project.name}</p>
                        <p className="mt-0.5 truncate font-mono text-[10px] text-white/35">
                          {project.path}
                        </p>
                        {project.last_opened && (
                          <p className="mt-1 text-[10px] text-white/25">
                            Opened {new Date(project.last_opened).toLocaleDateString()}
                          </p>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </>
      )}

      {(showManual || !bridgeReady) && (
        <ManualPathInput
          manualPath={manualPath}
          setManualPath={setManualPath}
          onPathChange={(path) => {
            setSelectedPath(path.trim() || null);
            if (!projectName.trim() && path.trim()) {
              setProjectName(basenameFromPath(path));
            }
          }}
        />
      )}

      {error && <p className="text-sm text-red-400/90">{error}</p>}
      {success && <p className="text-sm text-emerald-400/90">{success}</p>}

      <Button
        type="button"
        disabled={busy || !activePath}
        onClick={() => activePath && void handleSubmit(activePath, derivedName)}
        className="bg-white text-void hover:bg-white/90"
      >
        {primaryLabel}
      </Button>
    </div>
  );
}
