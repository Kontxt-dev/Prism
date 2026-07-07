"use client";

import { useState } from "react";
import {
  CheckCircle2,
  Clock,
  FolderOpen,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { useAsyncData } from "@/lib/hooks/use-async-data";
import { connectProject, listProjects, reindexProject, removeProject } from "@/lib/api/registry";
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

function IndexBadge({ status }: { status: IndexStatus }) {
  const cfg = STATUS_CONFIG[status];
  return (
    <span className={`flex items-center gap-1 text-xs ${cfg.color}`}>
      {cfg.icon}
      {cfg.label}
    </span>
  );
}

function ProjectCard({
  project,
  onReindex,
  onRemove,
  busy,
}: {
  project: Project;
  onReindex: (id: string, deep: boolean) => void;
  onRemove: (id: string) => void;
  busy: boolean;
}) {
  const lastSync = project.last_synced_at
    ? new Date(project.last_synced_at).toLocaleString()
    : "Never";

  return (
    <div className="flex flex-col gap-4 rounded-xl border border-white/[0.08] bg-white/[0.02] p-5">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="truncate font-medium text-white">{project.name}</p>
          <p className="mt-0.5 truncate font-mono text-xs text-white/35">{project.root_path}</p>
        </div>
        <IndexBadge status={project.index_status} />
      </div>

      <div className="flex items-center gap-4 text-xs text-white/35">
        <span>{project.file_count} files</span>
        <span>Last sync: {lastSync}</span>
        <span className="capitalize text-white/30">{project.source}</span>
      </div>

      {project.index_error && (
        <p className="rounded-lg border border-red-400/20 bg-red-400/[0.06] px-3 py-2 text-xs text-red-200/80">
          {project.index_error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2 border-t border-white/[0.05] pt-3">
        <Button
          disabled={busy}
          onClick={() => onReindex(project.id, false)}
          className="h-8 px-3 text-xs text-white/40 hover:bg-white/[0.04] hover:text-white/70"
        >
          <RefreshCw className="mr-1.5 h-3 w-3" />
          Fast scan
        </Button>
        <Button
          disabled={busy}
          onClick={() => onReindex(project.id, true)}
          className="h-8 px-3 text-xs text-white/40 hover:bg-white/[0.04] hover:text-white/70"
        >
          <RefreshCw className="mr-1.5 h-3 w-3" />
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

function AddProjectForm({ onAdded }: { onAdded: () => void }) {
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await connectProject({ name: name.trim(), root_path: path.trim() });
      setName("");
      setPath("");
      setOpen(false);
      onAdded();
    } catch (err) {
      setError(formatApiError(err, "Could not connect project"));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <Button
        onClick={() => setOpen(true)}
        className="bg-white text-void hover:bg-white/90"
      >
        <Plus className="mr-2 h-4 w-4" />
        Connect project
      </Button>
    );
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-5"
    >
      <p className="mb-4 text-sm font-medium text-white">Connect a new project</p>
      <div className="space-y-3">
        <div>
          <label className="mb-1 block text-xs text-white/40" htmlFor="proj-name">
            Project name
          </label>
          <input
            id="proj-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="my-app"
            required
            className="w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-sm text-white placeholder-white/25 focus:border-prism-cyan/40 focus:outline-none"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs text-white/40" htmlFor="proj-path">
            Workspace root path
          </label>
          <input
            id="proj-path"
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="/Users/me/projects/my-app"
            required
            className="w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 font-mono text-sm text-white placeholder-white/25 focus:border-prism-cyan/40 focus:outline-none"
          />
        </div>
      </div>
      {error && (
        <p className="mt-3 text-xs text-red-300/80">{error}</p>
      )}
      <div className="mt-4 flex gap-2">
        <Button type="submit" disabled={busy} className="bg-white text-void hover:bg-white/90">
          {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          Connect &amp; index
        </Button>
        <Button
          type="button"
          onClick={() => setOpen(false)}
          className="text-white/40 hover:text-white/60"
        >
          Cancel
        </Button>
      </div>
    </form>
  );
}

export default function ProjectsPage() {
  const { data, loading, error, reload } = useAsyncData(() => listProjects());
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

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

  const projects = data?.projects ?? [];

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Projects"
        title="Connected projects"
        description="Prism scans your workspace, indexes files, and uses the context when generating prompts."
      />

      <div className="mt-8">
        <AddProjectForm onAdded={reload} />
      </div>

      {message && (
        <p className="mt-4 rounded-xl border border-white/[0.08] bg-white/[0.03] px-4 py-3 text-sm text-white/55">
          {message}
        </p>
      )}

      {projects.length === 0 ? (
        <div className="mt-12 flex flex-col items-center py-16 text-center">
          <FolderOpen className="h-10 w-10 text-white/15" />
          <p className="mt-4 text-sm text-white/35">No projects connected yet.</p>
          <p className="mt-1 text-xs text-white/25">
            Click &quot;Connect project&quot; above, or run{" "}
            <code className="rounded bg-white/[0.06] px-1 font-mono text-xs">
              prism-bridge start
            </code>{" "}
            to auto-detect your workspace.
          </p>
        </div>
      ) : (
        <div className="mt-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {projects.map((p) => (
            <ProjectCard
              key={p.id}
              project={p}
              busy={busy === p.id}
              onReindex={handleReindex}
              onRemove={handleRemove}
            />
          ))}
        </div>
      )}
    </Container>
  );
}
