"use client";

import { useMemo, useState } from "react";
import {
  CheckCircle2,
  Clock,
  FolderOpen,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import {
  IndexProgressBar,
  IndexStatusBadge,
  isIndexingStatus,
  LiveIndicator,
} from "@/components/app/index-status-ui";
import { WorkspacePicker } from "@/components/app/workspace-picker";
import { useAsyncData } from "@/lib/hooks/use-async-data";
import { getActiveWorkspace } from "@/lib/api/connections";
import { listProjects, reindexProject, removeProject } from "@/lib/api/registry";
import { formatApiError } from "@/lib/api-client";
import type { IndexStatus, Project } from "@/lib/types/backend";

const STATUS_CONFIG: Record<IndexStatus, { label: string; icon: React.ReactNode; color: string }> =
  {
    pending: {
      label: "Pending",
      icon: <Clock className="h-3.5 w-3.5" />,
      color: "text-white/40",
    },
    indexing: {
      label: "Indexing…",
      icon: <Loader2 className="h-3.5 w-3.5 animate-spin" />,
      color: "text-prism-cyan/80",
    },
    indexing_fast: {
      label: "Scanning…",
      icon: <Loader2 className="h-3.5 w-3.5 animate-spin" />,
      color: "text-yellow-300/80",
    },
    ready_fast: {
      label: "Fast indexed",
      icon: <CheckCircle2 className="h-3.5 w-3.5" />,
      color: "text-prism-cyan/80",
    },
    indexing_deep: {
      label: "Deep indexing…",
      icon: <Loader2 className="h-3.5 w-3.5 animate-spin" />,
      color: "text-yellow-300/80",
    },
    ready: {
      label: "Fully indexed",
      icon: <CheckCircle2 className="h-3.5 w-3.5" />,
      color: "text-emerald-300/90",
    },
    failed: {
      label: "Failed",
      icon: <XCircle className="h-3.5 w-3.5" />,
      color: "text-red-300/80",
    },
  };

function ProjectCard({
  project,
  onReindex,
  onRemove,
  busy,
  isActive,
}: {
  project: Project;
  onReindex: (id: string, deep: boolean) => void;
  onRemove: (id: string) => void;
  busy: boolean;
  isActive?: boolean;
}) {
  const lastSync = project.last_synced_at
    ? new Date(project.last_synced_at).toLocaleString()
    : "Never";
  const displayPath = project.host_root_path ?? project.root_path;
  const indexing = isIndexingStatus(project.index_status);
  const cfg = STATUS_CONFIG[project.index_status];

  return (
    <div
      className={`flex flex-col gap-4 rounded-xl border p-5 transition ${
        isActive
          ? "border-prism-cyan/25 bg-prism-cyan/[0.04]"
          : "border-white/[0.08] bg-white/[0.02]"
      } ${indexing ? "ring-1 ring-yellow-300/10" : ""}`}
    >
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <p className="truncate font-medium text-white">{project.name}</p>
            {isActive && (
              <span className="shrink-0 rounded bg-prism-cyan/15 px-1.5 py-0.5 font-mono text-[9px] uppercase text-prism-cyan/90">
                Active
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate font-mono text-xs text-white/35" title={displayPath}>
            {displayPath}
          </p>
        </div>
        <span className={`flex shrink-0 items-center gap-1 text-xs ${cfg.color}`}>
          {cfg.icon}
          {cfg.label}
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-xs text-white/35">
        <span className="rounded bg-white/[0.04] px-2 py-0.5 font-mono">
          {project.file_count.toLocaleString()} files
        </span>
        <span>Synced {lastSync}</span>
        <span className="capitalize text-white/30">{project.source}</span>
      </div>

      {indexing && (
        <p className="text-xs text-white/40">
          Indexing in progress — this page updates automatically.
        </p>
      )}

      {project.index_error && (
        <p className="rounded-lg border border-red-400/20 bg-red-400/[0.06] px-3 py-2 text-xs text-red-200/80">
          {project.index_error}
        </p>
      )}

      {project.index_status === "indexing_deep" &&
        project.deep_scan_progress != null &&
        project.deep_scan_progress > 0 && (
          <IndexProgressBar progress={project.deep_scan_progress} />
        )}

      <div className="flex flex-wrap items-center gap-2 border-t border-white/[0.05] pt-3">
        <Button
          disabled={busy || indexing}
          onClick={() => onReindex(project.id, false)}
          className="h-8 px-3 text-xs text-white/40 hover:bg-white/[0.04] hover:text-white/70"
        >
          <RefreshCw className={`mr-1.5 h-3 w-3 ${busy ? "animate-spin" : ""}`} />
          Fast scan
        </Button>
        <Button
          disabled={busy || indexing}
          onClick={() => onReindex(project.id, true)}
          className="h-8 px-3 text-xs text-white/40 hover:bg-white/[0.04] hover:text-white/70"
        >
          <RefreshCw className={`mr-1.5 h-3 w-3 ${busy ? "animate-spin" : ""}`} />
          Deep scan
        </Button>
        <Button
          disabled={busy}
          onClick={() => onRemove(project.id)}
          className="ml-auto h-8 px-3 text-xs text-red-300/50 hover:bg-red-400/[0.06] hover:text-red-300/80"
        >
          <Trash2 className="mr-1.5 h-3 w-3" />
          Remove
        </Button>
      </div>
    </div>
  );
}

function ConnectProjectPanel({ onAdded, onClose }: { onAdded: () => void; onClose: () => void }) {
  return (
    <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-5">
      <div className="mb-4 flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-white">Connect a project</p>
          <p className="mt-1 text-xs text-white/40">
            Pick from recent Cursor projects, browse a folder, or enter a path — same as the
            dashboard.
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-lg p-1 text-white/35 hover:bg-white/[0.06] hover:text-white/60"
          aria-label="Close"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
      <WorkspacePicker mode="connect" onSuccess={onAdded} />
    </div>
  );
}

function ActiveWorkspaceBanner({
  workspace,
  reloading,
}: {
  workspace: { project_name: string | null; index_status: string | null; file_count: number } | null;
  reloading?: boolean;
}) {
  if (!workspace?.project_name) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-prism-cyan/15 bg-prism-cyan/[0.04] px-4 py-3">
      <div>
        <p className="text-xs text-white/45">Currently active in Cursor</p>
        <p className="mt-0.5 text-sm font-medium text-white">{workspace.project_name}</p>
      </div>
      <div className="flex items-center gap-3">
        <IndexStatusBadge status={workspace.index_status} />
        <span className="font-mono text-[10px] text-white/35">
          {workspace.file_count} files
        </span>
        {reloading && <Loader2 className="h-3.5 w-3.5 animate-spin text-white/30" />}
      </div>
    </div>
  );
}

export default function ProjectsPage() {
  const [connectOpen, setConnectOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const { data: workspace, reloading: workspaceReloading } = useAsyncData(
    () => getActiveWorkspace(),
    { poll: 5000 },
  );

  const { data, loading, error, reload, reloading } = useAsyncData(
    () => listProjects(),
    { poll: 5000 },
  );

  const projects = data?.projects ?? [];
  const anyIndexing = useMemo(
    () => projects.some((p) => isIndexingStatus(p.index_status)),
    [projects],
  );

  const handleReindex = async (projectId: string, deep: boolean) => {
    setBusy(projectId);
    setMessage(null);
    try {
      const res = await reindexProject(projectId, deep);
      setMessage(res.message);
      reload();
    } catch (err) {
      setMessage(formatApiError(err, "Could not reindex"));
    } finally {
      setBusy(null);
    }
  };

  const handleRemove = async (projectId: string) => {
    if (!window.confirm("Remove this project? Indexed data will be deleted.")) return;
    setBusy(projectId);
    try {
      await removeProject(projectId);
      reload();
    } catch (err) {
      setMessage(formatApiError(err, "Could not remove project"));
    } finally {
      setBusy(null);
    }
  };

  if (loading) return <LoadingState message="Loading projects…" />;
  if (error) {
    return (
      <Container className="py-12">
        <p className="text-red-200/90">{error}</p>
      </Container>
    );
  }

  const activeProjectId = workspace?.project_id ?? null;

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Projects"
        title="Connected projects"
        description="Prism scans your workspace, builds a dependency graph, and uses that context when generating prompts."
        action={
          <div className="flex items-center gap-2">
            <LiveIndicator active={anyIndexing || workspaceReloading || reloading} />
            {!connectOpen && (
              <Button
                onClick={() => setConnectOpen(true)}
                className="bg-white text-void hover:bg-white/90"
              >
                <Plus className="mr-2 h-4 w-4" />
                Connect project
              </Button>
            )}
          </div>
        }
      />

      <div className="mt-6 space-y-4">
        <ActiveWorkspaceBanner workspace={workspace} reloading={workspaceReloading} />

        {connectOpen && (
          <ConnectProjectPanel
            onAdded={() => {
              reload();
              setConnectOpen(false);
              setMessage("Project connected — indexing started.");
            }}
            onClose={() => setConnectOpen(false)}
          />
        )}
      </div>

      {message && (
        <p className="mt-4 rounded-xl border border-white/[0.08] bg-white/[0.03] px-4 py-3 text-sm text-white/55">
          {message}
        </p>
      )}

      {anyIndexing && (
        <p className="mt-4 flex items-center gap-2 text-xs text-yellow-300/70">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Indexing in progress — status refreshes every few seconds.
        </p>
      )}

      {projects.length === 0 ? (
        <div className="mt-12 flex flex-col items-center py-16 text-center">
          <FolderOpen className="h-10 w-10 text-white/15" />
          <p className="mt-4 text-sm text-white/35">No projects connected yet.</p>
          <p className="mt-1 max-w-sm text-xs text-white/25">
            Click Connect project to pick from your recent Cursor workspaces, or open the
            dashboard for the same experience.
          </p>
          {!connectOpen && (
            <Button
              onClick={() => setConnectOpen(true)}
              className="mt-6 bg-white text-void hover:bg-white/90"
            >
              <Plus className="mr-2 h-4 w-4" />
              Connect project
            </Button>
          )}
        </div>
      ) : (
        <div className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {projects.map((p) => (
            <ProjectCard
              key={p.id}
              project={p}
              busy={busy === p.id}
              isActive={p.id === activeProjectId}
              onReindex={handleReindex}
              onRemove={handleRemove}
            />
          ))}
        </div>
      )}
    </Container>
  );
}
