"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import {
  ArrowRight,
  Check,
  FolderGit2,
  Monitor,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  RotateCcw,
  Network,
  GitBranch,
  Layers,
} from "lucide-react";
import { EmptyState, LoadingState } from "@/components/app/app-shell";
import { NotionContextPanel } from "@/components/app/notion-context-panel";
import { WorkContextPanel } from "@/components/app/work-context-panel";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { GithubIcon } from "@/components/ui/github-icon";
import { Input } from "@/components/ui/input";
import {
  connectProjectFromDevice,
  connectGitHubProject,
  cancelProjectIndex,
  deleteProject,
  formatApiError,
  getProjectInsights,
  getProjectStatus,
  listAgentDevices,
  listConnectors,
  listGitHubRepos,
  listProjects,
  reindexProject,
  revokeAgentDevice,
  searchSymbols,
  type AgentDeviceDetail,
  type ConnectorStatus,
  type DiscoveredRepo,
  type GitHubRepo,
  type Project,
  type SearchHit,
  type GraphInsights,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

/* ── helpers ─────────────────────────────────────────────────── */

const STATUS_LABELS: Record<string, string> = {
  pending: "Pending",
  indexing_structural: "Indexing structure…",
  ready_structural: "Searchable",
  indexing_semantic: "Enhancing…",
  ready_semantic: "Fully indexed",
  failed: "Failed",
  cancelled: "Cancelled",
};

const ENRICHMENT_STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  summaries: "Summarizing symbols",
  embeddings: "Embedding symbols",
  chunk_embeddings: "Embedding code",
  graph: "Building graph",
  finalize: "Finalizing",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

function enrichmentLabel(stage: string | null | undefined): string {
  if (!stage) return "Enriching";
  return ENRICHMENT_STAGE_LABELS[stage] ?? stage;
}

function statusBadgeClass(status: string) {
  if (status === "ready_semantic") return "badge-emerald";
  if (status === "ready_structural") return "badge-cyan";
  if (status === "failed") return "badge-red";
  if (status === "cancelled") return "badge-muted";
  if (status.startsWith("indexing")) return "badge-amber";
  return "badge-muted";
}

function modeBadgeClass(mode: string) {
  if (mode === "Hybrid") return "badge-violet";
  if (mode === "GitHub") return "badge-cyan";
  return "badge-amber";
}

function modeLabel(project: Project): string {
  if (project.index_mode === "hybrid") return "Hybrid";
  if (project.index_mode === "github_only" || project.source === "github") return "GitHub";
  if (project.index_mode === "agent_only" || project.source === "agent") return "Agent";
  return project.source;
}

function isIndexing(status: string) {
  return status.startsWith("indexing");
}

/* ── sub-components ──────────────────────────────────────────── */

function DeviceCard({
  device,
  selected,
  onClick,
  onRemove,
  busy,
}: {
  device: AgentDeviceDetail;
  selected: boolean;
  onClick: () => void;
  onRemove?: () => void;
  busy?: boolean;
}) {
  const os = device.system_json?.os as string | undefined;
  const arch = device.system_json?.arch as string | undefined;
  const repoCount = device.repos_json?.length ?? 0;

  return (
    <div
      className={cn(
        "relative w-full rounded-2xl border p-4 text-left transition-all duration-200 ease-premium",
        selected
          ? "border-brand/30 bg-brand-soft "
          : "border-line bg-surface hover:border-line-strong hover:bg-canvas",
      )}
    >
      <button type="button" onClick={onClick} className="w-full text-left">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className={cn(
                "flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border",
                selected ? "border-brand/20 bg-brand-soft" : "border-line bg-canvas",
              )}
            >
              <Monitor className={cn("h-4 w-4", selected ? "text-brand" : "text-ink-muted")} />
            </div>
            <div>
              <p className="font-medium text-sm text-ink leading-tight">
                {device.hostname || device.name}
              </p>
              {(os || arch) && (
                <p className="mt-0.5 text-[12px] text-ink-faint">
                  {[os, arch].filter(Boolean).join(" · ")}
                  {device.agent_version && ` · v${device.agent_version}`}
                  {repoCount > 0 && ` · ${repoCount} repos`}
                </p>
              )}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
            {device.is_online ? (
              <>
                <div className="dot-online" />
                <span className="text-[12px] text-emerald-700">Online</span>
              </>
            ) : (
              <>
                <div className="dot-offline" />
                <span className="text-[12px] text-ink-faint">Offline</span>
              </>
            )}
          </div>
        </div>
      </button>
      {!device.is_online && onRemove && (
        <button
          type="button"
          disabled={busy}
          onClick={(e) => {
            e.stopPropagation();
            onRemove();
          }}
          className="absolute bottom-3 right-3 flex items-center gap-1 rounded-lg border border-line bg-canvas px-2 py-1 text-[12px] font-medium text-ink-muted transition-colors hover:border-red-300 hover:bg-red-50 hover:text-red-700 disabled:opacity-50"
        >
          <Trash2 className="h-3 w-3" />
          Remove
        </button>
      )}
    </div>
  );
}

function RepoCard({
  repo,
  onIndex,
  busy,
  alreadyIndexed,
}: {
  repo: DiscoveredRepo;
  onIndex: () => void;
  busy: boolean;
  alreadyIndexed: boolean;
}) {
  return (
    <div
      className={cn(
        "group relative flex flex-col gap-3 rounded-2xl border p-4 transition-all duration-200",
        alreadyIndexed
          ? "border-emerald-600/20 bg-emerald-50/80"
          : "border-line bg-surface hover:border-brand/20 hover:bg-brand-soft/50",
      )}
    >
      <div className="flex items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-line bg-canvas transition-colors group-hover:border-brand/20">
          <FolderGit2 className="h-4 w-4 text-ink-muted transition-colors group-hover:text-brand" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="font-medium text-sm text-ink truncate">{repo.name}</p>
          <p className="mt-0.5 text-[12px] text-ink-faint truncate">{repo.path}</p>
        </div>
      </div>
      {alreadyIndexed ? (
        <span className="badge-emerald self-start">
          <Check className="mr-1 h-3 w-3" />
          Indexed
        </span>
      ) : (
        <Button
          variant="cyan"
          size="sm"
          onClick={onIndex}
          disabled={busy}
          className="self-start"
        >
          <ArrowRight className="h-3.5 w-3.5" />
          Index
        </Button>
      )}
    </div>
  );
}

function GitHubRepoCard({
  repo,
  onIndex,
  busy,
  alreadyIndexed,
}: {
  repo: GitHubRepo;
  onIndex: () => void;
  busy: boolean;
  alreadyIndexed: boolean;
}) {
  return (
    <div
      className={cn(
        "group relative flex flex-col gap-3 rounded-2xl border p-4 transition-all duration-200",
        alreadyIndexed
          ? "border-emerald-600/20 bg-emerald-50/80"
          : "border-line bg-surface hover:border-brand/20 hover:bg-brand-soft/50",
      )}
    >
      <div className="flex items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-line bg-canvas transition-colors group-hover:border-brand/20">
          <GithubIcon className="h-4 w-4 text-ink-muted transition-colors group-hover:text-brand" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="font-medium text-sm text-ink truncate">{repo.name}</p>
          <p className="mt-0.5 text-[12px] text-ink-faint truncate">{repo.full_name}</p>
        </div>
        {repo.private && <span className="badge-muted shrink-0">Private</span>}
      </div>
      {alreadyIndexed ? (
        <span className="badge-emerald self-start">
          <Check className="mr-1 h-3 w-3" />
          Indexed
        </span>
      ) : (
        <Button
          variant="cyan"
          size="sm"
          onClick={onIndex}
          disabled={busy}
          className="self-start"
        >
          <ArrowRight className="h-3.5 w-3.5" />
          Index
        </Button>
      )}
    </div>
  );
}

function ProjectCard({
  project,
  selected,
  onClick,
  onReindex,
  onCancel,
  onDelete,
  busy,
}: {
  project: Project;
  selected: boolean;
  onClick: () => void;
  onReindex: () => void;
  onCancel: () => void;
  onDelete: () => void;
  busy: boolean;
}) {
  const mode = modeLabel(project);
  const statusLabel = STATUS_LABELS[project.index_status] ?? project.index_status;
  const indexing = isIndexing(project.index_status);

  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl border transition-all duration-200 ease-premium",
        selected ? "border-brand/30 bg-brand-soft/40 shadow-card" : "border-line bg-surface",
      )}
    >
      <button type="button" onClick={onClick} className="w-full p-4 text-left">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className={cn(
                "flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border",
                selected ? "border-brand/20 bg-brand-soft" : "border-line bg-canvas",
              )}
            >
              <GitBranch className={cn("h-4 w-4", selected ? "text-brand" : "text-ink-muted")} />
            </div>
            <div>
              <p className="font-medium text-sm text-ink">{project.name}</p>
              {project.github_repo_full_name && (
                <p className="mt-0.5 text-[12px] text-ink-faint">
                  {project.github_repo_full_name}
                </p>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className={modeBadgeClass(mode)}>{mode}</span>
            <span className={cn("badge", statusBadgeClass(project.index_status))}>
              {indexing && <div className="dot-indexing mr-1.5 scale-75" />}
              {project.index_status === "ready_semantic" && (
                <Check className="mr-1 h-2.5 w-2.5" />
              )}
              {statusLabel}
            </span>
          </div>
        </div>

        <div className="mt-3 flex items-center gap-4 text-[12px] text-ink-faint">
          <span>{project.file_count.toLocaleString()} files</span>
          <span className="h-px w-4 bg-line" />
          <span>{project.symbol_count.toLocaleString()} symbols</span>
          {(project.local_ahead_count ?? 0) > 0 && (
            <>
              <span className="h-px w-4 bg-line" />
              <span className="text-amber-700">{project.local_ahead_count} local ahead</span>
            </>
          )}
          {(project.semantic_lag ?? 0) > 0 && (
            <>
              <span className="h-px w-4 bg-line" />
              <span className="text-ink-muted">{project.semantic_lag} semantic lag</span>
            </>
          )}
        </div>

        {project.index_status === "indexing_semantic" && (project.enrichment_total ?? 0) > 0 && (
          <div className="mt-3 px-0.5">
            <div className="h-1.5 overflow-hidden rounded-full bg-line">
              <div
                className="h-full rounded-full bg-brand transition-all duration-500"
                style={{
                  width: `${Math.min(
                    100,
                    Math.round(
                      ((project.enrichment_completed ?? 0) / (project.enrichment_total ?? 1)) * 100,
                    ),
                  )}%`,
                }}
              />
            </div>
            <p className="mt-1.5 text-[12px] font-medium text-ink-faint">
              {enrichmentLabel(project.enrichment_stage)} — {project.enrichment_completed ?? 0}/
              {project.enrichment_total}
              {(project.enrichment_stage === "embeddings" ||
                project.enrichment_stage === "chunk_embeddings" ||
                project.enrichment_stage === "summaries") &&
                (project.enrichment_offset ?? 0) > 0 && (
                  <span className="text-ink-faint"> · offset {project.enrichment_offset}</span>
                )}
            </p>
          </div>
        )}
      </button>

      {selected && (
        <div className="flex items-center gap-2 border-t border-line px-4 py-3">
          {indexing && (
            <Button variant="ghost" size="sm" onClick={onCancel} disabled={busy}>
              <RotateCcw className="h-3.5 w-3.5" />
              Stop indexing
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={onReindex} disabled={busy}>
            <RotateCcw className="h-3.5 w-3.5" />
            Reindex
          </Button>
          <Button variant="danger" size="sm" onClick={onDelete} disabled={busy}>
            <Trash2 className="h-3.5 w-3.5" />
            Remove
          </Button>
        </div>
      )}
    </div>
  );
}

function SearchHitRow({ hit }: { hit: SearchHit }) {
  return (
    <div className="group rounded-xl border border-line bg-surface px-4 py-3 transition-all hover:border-brand/20 hover:bg-brand-soft/50">
      <div className="flex items-start justify-between gap-3">
        <p className="font-mono text-sm text-brand leading-tight">{hit.qualified_name}</p>
        {hit.source && <span className="badge-muted shrink-0">{hit.source}</span>}
      </div>
      <p className="mt-1 text-[12px] text-ink-faint">
        {hit.file_path}
        {hit.start_line ? `:${hit.start_line}` : ""}
      </p>
      {hit.summary && (
        <p className="mt-2 text-[12px] text-ink-muted leading-relaxed">{hit.summary}</p>
      )}
    </div>
  );
}

function GraphInsightsPanel({ insights }: { insights: GraphInsights }) {
  const maxEdges = Math.max(...(insights.god_nodes.map((n) => n.edge_count) || [1]));

  return (
    <div className="space-y-8">
      {insights.graph_diff?.summary && insights.graph_diff.summary !== "no changes" && (
        <div className="rounded-xl border border-brand/20 bg-brand/[0.04] px-4 py-3">
          <p className="text-[12px] text-brand">
            <span className="text-ink-muted">Last sync · </span>
            {insights.graph_diff.summary}
          </p>
        </div>
      )}

      {insights.god_nodes.length > 0 && (
        <div>
          <div className="mb-4 flex items-center gap-2">
            <Network className="h-4 w-4 text-brand" />
            <h3 className="text-[12px] font-medium text-ink-muted">
              Hub Symbols
            </h3>
          </div>
          <div className="space-y-2.5">
            {insights.god_nodes.slice(0, 6).map((node, i) => (
              <div key={node.symbol_id} className="flex items-center gap-3">
                <span className="w-4 shrink-0 text-right text-[12px] text-ink-faint">
                  {i + 1}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="font-mono text-xs text-ink-soft truncate">{node.qualified_name}</p>
                  <div className="mt-1 h-1 rounded-full bg-canvas">
                    <div
                      className="insight-bar h-full rounded-full transition-all duration-500"
                      style={{ width: `${Math.max(4, (node.edge_count / maxEdges) * 100)}%` }}
                    />
                  </div>
                </div>
                <span className="shrink-0 text-[12px] text-ink-faint">
                  {node.edge_count}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {insights.communities.length > 0 && (
        <div>
          <div className="mb-4 flex items-center gap-2">
            <Layers className="h-4 w-4 text-ink-muted" />
            <h3 className="text-[12px] font-medium text-ink-muted">
              Communities
            </h3>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {insights.communities.slice(0, 6).map((c) => (
              <div key={c.community_id} className="community-chip">
                <p className="font-display text-[13px] font-medium text-ink">{c.label}</p>
                <p className="mt-1 text-[12px] text-ink-faint">
                  {c.symbol_count} symbols
                </p>
                {c.top_symbols.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {c.top_symbols.slice(0, 3).map((s) => (
                      <span
                        key={s}
                        className="rounded-md bg-canvas px-1.5 py-0.5 text-[11px] text-ink-muted"
                      >
                        {s.split(".").pop() ?? s}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {insights.surprising_connections.length > 0 && (
        <div>
          <div className="mb-4 flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-ink-muted" />
            <h3 className="text-[12px] font-medium text-ink-muted">
              Surprising Connections
            </h3>
          </div>
          <div className="space-y-2">
            {insights.surprising_connections.slice(0, 4).map((conn, i) => (
              <div key={i} className="connection-arrow">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-[12px] text-brand truncate">
                    {conn.from_name.split(".").pop() ?? conn.from_name}
                  </span>
                  <ArrowRight className="h-3 w-3 shrink-0 text-ink-faint" />
                  <span className="text-[12px] text-ink-soft truncate">
                    {conn.to_name.split(".").pop() ?? conn.to_name}
                  </span>
                </div>
                {conn.why && (
                  <p className="mt-2 text-[11px] leading-relaxed text-ink-faint">{conn.why}</p>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ── main page ───────────────────────────────────────────────── */

export default function ProjectsPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <ProjectsPageInner />
    </Suspense>
  );
}

function ProjectsPageInner() {
  const searchParams = useSearchParams();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [gitHubRepos, setGitHubRepos] = useState<GitHubRepo[]>([]);
  const [gitHubConnected, setGitHubConnected] = useState(false);
  const [githubLoading, setGithubLoading] = useState(false);
  const [githubError, setGithubError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<SearchHit[]>([]);
  const [insights, setInsights] = useState<GraphInsights | null>(null);
  const [busy, setBusy] = useState(false);
  const [workspaceTab, setWorkspaceTab] = useState<"search" | "context" | "insights">("search");
  const [sourceTab, setSourceTab] = useState<"local" | "github">("local");
  const [showGitHubSuccess, setShowGitHubSuccess] = useState(false);

  const loadAll = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [projectData, deviceData, connectorData] = await Promise.all([
        listProjects(accessToken),
        listAgentDevices(accessToken),
        listConnectors(accessToken),
      ]);
      setProjects(projectData);
      setDevices(deviceData);
      
      const ghConnected = connectorData.some(c => c.provider === "github" && c.connected);
      setGitHubConnected(ghConnected);
      
      if (ghConnected) {
        setGithubLoading(true);
        setGithubError(null);
        listGitHubRepos(accessToken)
          .then(setGitHubRepos)
          .catch((err) => {
            setGitHubRepos([]);
            setGithubError(formatApiError(err, "Failed to load GitHub repos"));
          })
          .finally(() => setGithubLoading(false));
      }

      const onlineDevice = deviceData.find((d) => d.is_online);
      if (onlineDevice) {
        setSelectedDeviceId(onlineDevice.id);
      } else if (!selectedDeviceId && deviceData.length > 0) {
        setSelectedDeviceId(deviceData[0].id);
      } else if (
        selectedDeviceId &&
        !deviceData.some((d) => d.id === selectedDeviceId)
      ) {
        setSelectedDeviceId(deviceData[0]?.id ?? null);
      }
      if (!selectedId && projectData.length > 0) setSelectedId(projectData[0].id);
    } catch (err) {
      setError(formatApiError(err, "Failed to load"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, selectedDeviceId, selectedId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);
  
  useEffect(() => {
    // Handle GitHub success redirect
    if (searchParams.get("github") === "connected") {
      setShowGitHubSuccess(true);
      setSourceTab("github");
      setTimeout(() => setShowGitHubSuccess(false), 5000);
    }
    // Handle source parameter
    const source = searchParams.get("source");
    if (source === "github") {
      setSourceTab("github");
    }
  }, [searchParams]);
  
  useEffect(() => {
    // Auto-select default tab
    if (sourceTab === "local" && devices.length === 0 && gitHubConnected) {
      setSourceTab("github");
    } else if (sourceTab === "github" && !gitHubConnected && devices.length > 0) {
      setSourceTab("local");
    }
  }, [sourceTab, devices.length, gitHubConnected]);

  useEffect(() => {
    if (!accessToken || !selectedId) return;
    void getProjectInsights(accessToken, selectedId)
      .then(setInsights)
      .catch(() => setInsights(null));
  }, [accessToken, selectedId, projects]);

  useEffect(() => {
    if (!accessToken) return;
    const interval = setInterval(() => {
      void listAgentDevices(accessToken)
        .then((deviceData) => {
          setDevices(deviceData);
          const online = deviceData.find((d) => d.is_online);
          if (online) {
            setSelectedDeviceId((current) => {
              const currentDevice = deviceData.find((d) => d.id === current);
              if (!current || !currentDevice?.is_online) return online.id;
              return current;
            });
          }
        })
        .catch(() => undefined);
      if (selectedId) {
        void getProjectStatus(accessToken, selectedId)
          .then((status) =>
            setProjects((prev) =>
              prev.map((p) =>
                p.id === selectedId
                  ? {
                      ...p,
                      index_status: status.index_status,
                      file_count: status.file_count,
                      symbol_count: status.symbol_count,
                      enrichment_total: status.enrichment_total,
                      enrichment_completed: status.enrichment_completed,
                      enrichment_stage: status.enrichment_stage,
                      enrichment_heartbeat_at: status.enrichment_heartbeat_at,
                      enrichment_offset: status.enrichment_offset,
                      semantic_lag: status.semantic_lag,
                      index_cancelled_at: status.index_cancelled_at,
                      index_cancel_reason: status.index_cancel_reason,
                    }
                  : p,
              ),
            ),
          )
          .catch(() => undefined);
      }
    }, 5000);
    return () => clearInterval(interval);
  }, [accessToken, selectedId]);

  const handleIndexRepo = async (repo: DiscoveredRepo) => {
    if (!accessToken || !selectedDeviceId) return;
    setBusy(true);
    setError(null);
    try {
      const project = await connectProjectFromDevice(accessToken, {
        device_id: selectedDeviceId,
        name: repo.name,
        host_root_path: repo.path,
      });
      setProjects((prev) => [project, ...prev]);
      setSelectedId(project.id);
    } catch (err) {
      setError(formatApiError(err, "Failed to start indexing"));
    } finally {
      setBusy(false);
    }
  };
  
  const handleIndexGitHubRepo = async (repo: GitHubRepo) => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const project = await connectGitHubProject(accessToken, {
        repo_full_name: repo.full_name,
        branch: repo.default_branch,
        name: repo.name,
        // Link selected local agent at create time so index_mode becomes hybrid.
        ...(selectedDeviceId ? { device_id: selectedDeviceId } : {}),
      });
      setProjects((prev) => [project, ...prev]);
      setSelectedId(project.id);
    } catch (err) {
      setError(formatApiError(err, "Failed to start indexing"));
    } finally {
      setBusy(false);
    }
  };

  const handleReindex = async (projectId: string) => {
    if (!accessToken) return;
    setBusy(true);
    try {
      const updated = await reindexProject(accessToken, projectId);
      setProjects((prev) => prev.map((p) => (p.id === projectId ? updated : p)));
    } catch (err) {
      setError(formatApiError(err, "Failed to reindex"));
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async (projectId: string) => {
    if (!accessToken) return;
    setBusy(true);
    try {
      const updated = await cancelProjectIndex(accessToken, projectId);
      setProjects((prev) => prev.map((p) => (p.id === projectId ? updated : p)));
    } catch (err) {
      setError(formatApiError(err, "Failed to stop indexing"));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteDevice = async (deviceId: string) => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await revokeAgentDevice(accessToken, deviceId);
      setDevices((prev) => prev.filter((d) => d.id !== deviceId));
      if (selectedDeviceId === deviceId) {
        setSelectedDeviceId(null);
      }
    } catch (err) {
      setError(formatApiError(err, "Failed to remove computer"));
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (projectId: string) => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await deleteProject(accessToken, projectId);
      setProjects((prev) => prev.filter((p) => p.id !== projectId));
      if (selectedId === projectId) setSelectedId(null);
    } catch (err) {
      setError(formatApiError(err, "Failed to remove project"));
    } finally {
      setBusy(false);
    }
  };

  const handleSearch = async () => {
    if (!accessToken || !selectedId || !searchQuery.trim()) return;
    setBusy(true);
    try {
      const result = await searchSymbols(accessToken, selectedId, searchQuery.trim(), "hybrid");
      setSearchHits(result.hits);
    } catch (err) {
      setError(formatApiError(err, "Search failed"));
    } finally {
      setBusy(false);
    }
  };

  const selectedDevice = devices.find((d) => d.id === selectedDeviceId) ?? null;
  const selected = projects.find((p) => p.id === selectedId) ?? null;
  const repos = (selectedDevice?.repos_json ?? []) as DiscoveredRepo[];
  const indexedPaths = new Set(projects.map((p) => p.host_root_path).filter(Boolean));
  const indexedGitHubRepos = new Set(projects.map((p) => p.github_repo_full_name).filter(Boolean));

  return (
    <Container className="py-10 sm:py-12">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="eyebrow">Projects</p>
          <h1 className="mt-2 font-display text-display-lg text-ink">Code Intelligence</h1>
          <p className="mt-2.5 max-w-lg text-[15px] leading-relaxed tracking-[-0.011em] text-ink-muted">
            Index and explore code repositories from your local agent or GitHub. Manage agents and services in{" "}
            <Link href="/app/connections" className="text-brand hover:underline">Connections</Link>.
          </p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void loadAll()}
          disabled={loading || busy}
        >
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
          Refresh
        </Button>
      </div>

      {!loading && (projects.length > 0 || devices.length > 0) && (
        <div className="mt-6 flex flex-wrap gap-8 border-b border-line pb-6">
          {[
            { label: "Computers", value: devices.length },
            { label: "Repositories", value: projects.length },
            {
              label: "Files indexed",
              value: projects.reduce((s, p) => s + p.file_count, 0).toLocaleString(),
            },
            {
              label: "Symbols",
              value: projects.reduce((s, p) => s + p.symbol_count, 0).toLocaleString(),
            },
          ].map((stat) => (
            <div key={stat.label}>
              <p className="font-display text-xl font-semibold text-ink">{stat.value}</p>
              <p className="mt-0.5 text-[12px] text-ink-faint">{stat.label}</p>
            </div>
          ))}
        </div>
      )}

      {error && (
        <div className="mt-6 rounded-lg border border-red-200 bg-red-50 px-4 py-3">
          <p className="text-sm text-red-700">{error}</p>
        </div>
      )}
      
      {showGitHubSuccess && (
        <div className="mt-6 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3">
          <p className="text-sm text-emerald-700">
            <Check className="mr-1 inline h-4 w-4" />
            GitHub connected — pick a repository to index
          </p>
        </div>
      )}

      {/* Add repositories section */}
      <section className="mt-8">
        <div className="mb-4">
          <h2 className="font-display text-base font-semibold text-ink">Add repository</h2>
          <p className="mt-1 text-sm text-ink-muted">
            Index a repository from your local agent or GitHub.
          </p>
        </div>

        <div className="tab-list mb-6">
          <button
            type="button"
            className={cn("tab-trigger", sourceTab === "local" && "tab-trigger-active")}
            onClick={() => setSourceTab("local")}
          >
            <Monitor className="mr-1.5 h-3.5 w-3.5" />
            Local agent
          </button>
          <button
            type="button"
            className={cn("tab-trigger", sourceTab === "github" && "tab-trigger-active")}
            onClick={() => setSourceTab("github")}
          >
            <GithubIcon className="mr-1.5 h-3.5 w-3.5" />
            GitHub
          </button>
        </div>

        {sourceTab === "local" && (
          <div>
            {devices.length === 0 ? (
              <div className="card-elevated p-6 text-center">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-canvas">
                  <Monitor className="h-5 w-5 text-ink-muted" />
                </div>
                <h3 className="mt-4 font-display text-base font-semibold text-ink">
                  No desktop agent paired
                </h3>
                <p className="mt-2 text-sm text-ink-muted">
                  Install Kontxt Agent on your computer and pair it to index local repositories.
                </p>
                <Link href="/app/connections">
                  <Button variant="primary" size="sm" className="mt-4">
                    <ArrowRight className="h-3.5 w-3.5" />
                    Connect in Connections
                  </Button>
                </Link>
              </div>
            ) : (
              <div>
                <div className="mb-3 flex items-center justify-between">
                  <h3 className="text-sm font-medium text-ink">Select a computer</h3>
                  <span className="badge-muted">{devices.length}</span>
                </div>

                <div className="mb-6 grid gap-3 sm:grid-cols-2">
                  {devices.map((device) => (
                    <DeviceCard
                      key={device.id}
                      device={device}
                      selected={selectedDeviceId === device.id}
                      onClick={() => setSelectedDeviceId(device.id)}
                      onRemove={
                        !device.is_online
                          ? () => void handleDeleteDevice(device.id)
                          : undefined
                      }
                      busy={busy}
                    />
                  ))}
                </div>

                {selectedDevice && (
                  <div>
                    <div className="mb-3">
                      <h3 className="text-sm font-medium text-ink">
                        Repositories on {selectedDevice.hostname || selectedDevice.name}
                      </h3>
                      <p className="mt-1 text-[12px] text-ink-muted">
                        Click a repo to start indexing.
                      </p>
                    </div>

                    {!selectedDevice.is_online && repos.length === 0 ? (
                      <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
                        <p className="text-sm text-amber-800">
                          Computer is offline — open Kontxt Agent to bring it online.
                        </p>
                      </div>
                    ) : repos.length === 0 ? (
                      <EmptyState
                        icon={FolderGit2}
                        title="No repositories found"
                        description="Kontxt Agent scans common project folders. Heartbeat refreshes every 15 seconds."
                      />
                    ) : (
                      <div className="space-y-4">
                        {!selectedDevice.is_online && (
                          <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
                            <p className="text-sm text-amber-800">
                              Showing last known repositories — bring the agent online to index.
                            </p>
                          </div>
                        )}
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                          {repos.map((repo) => (
                            <RepoCard
                              key={repo.path}
                              repo={repo}
                              onIndex={() => void handleIndexRepo(repo)}
                              busy={busy || !selectedDevice.is_online}
                              alreadyIndexed={indexedPaths.has(repo.path)}
                            />
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {sourceTab === "github" && (
          <div>
            {!gitHubConnected ? (
              <div className="card-elevated p-6 text-center">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-canvas">
                  <GithubIcon className="h-5 w-5 text-ink-muted" />
                </div>
                <h3 className="mt-4 font-display text-base font-semibold text-ink">
                  GitHub not connected
                </h3>
                <p className="mt-2 text-sm text-ink-muted">
                  Connect your GitHub account to browse and index repositories.
                </p>
                <Link href="/app/connections">
                  <Button variant="primary" size="sm" className="mt-4">
                    <ArrowRight className="h-3.5 w-3.5" />
                    Connect GitHub
                  </Button>
                </Link>
              </div>
            ) : (
              <div>
                <div className="mb-3 flex items-center justify-between">
                  <h3 className="text-sm font-medium text-ink">GitHub repositories</h3>
                  {gitHubRepos.length > 0 && (
                    <span className="badge-muted">{gitHubRepos.length}</span>
                  )}
                </div>

                {githubLoading ? (
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {[0, 1, 2].map((i) => (
                      <div key={i} className="skeleton h-24 rounded-xl" />
                    ))}
                  </div>
                ) : githubError ? (
                  <EmptyState
                    icon={GithubIcon}
                    title="Couldn't load repositories"
                    description={githubError}
                  />
                ) : gitHubRepos.length === 0 ? (
                  <EmptyState
                    icon={GithubIcon}
                    title="No repositories found"
                    description="Connect a GitHub account with repository access."
                  />
                ) : (
                  <div>
                    <div className="mb-4">
                      <Input
                        placeholder="Search repositories..."
                        className="max-w-md"
                      />
                    </div>
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      {gitHubRepos.slice(0, 50).map((repo) => (
                        <GitHubRepoCard
                          key={repo.id}
                          repo={repo}
                          onIndex={() => void handleIndexGitHubRepo(repo)}
                          busy={busy}
                          alreadyIndexed={indexedGitHubRepos.has(repo.full_name)}
                        />
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Indexed projects — primary surface */}
      <section className="mt-10">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="font-display text-base font-semibold text-ink">Indexed projects</h2>
          {projects.length > 0 && <span className="badge-muted">{projects.length}</span>}
        </div>

        {loading ? (
          <div className="space-y-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className="skeleton h-24 rounded-xl" />
            ))}
          </div>
        ) : projects.length === 0 ? (
          <EmptyState
            icon={GitBranch}
            title="No repositories indexed yet"
            description="Add a repository from your local agent or GitHub to start code intelligence indexing."
          />
        ) : (
          <div className="space-y-3">
            {projects.map((project) => (
              <ProjectCard
                key={project.id}
                project={project}
                selected={selectedId === project.id}
                onClick={() => setSelectedId(project.id)}
                onReindex={() => void handleReindex(project.id)}
                onCancel={() => void handleCancel(project.id)}
                onDelete={() => void handleDelete(project.id)}
                busy={busy}
              />
            ))}
          </div>
        )}
      </section>

      {/* Workspace tools — tabbed to reduce clutter */}
      {selected && (
        <section className="mt-10">
          <div className="mb-1">
            <h2 className="font-display text-base font-semibold text-ink">
              Workspace · {selected.name}
            </h2>
            <p className="mt-1 text-sm text-ink-muted">
              Search symbols, link work context, or review graph insights.
            </p>
          </div>

          <div className="mt-5">
            <div className="tab-list">
            <button
              type="button"
              className={cn("tab-trigger", workspaceTab === "search" && "tab-trigger-active")}
              onClick={() => setWorkspaceTab("search")}
            >
              Search
            </button>
            <button
              type="button"
              className={cn("tab-trigger", workspaceTab === "context" && "tab-trigger-active")}
              onClick={() => setWorkspaceTab("context")}
            >
              Work context
            </button>
            <button
              type="button"
              className={cn("tab-trigger", workspaceTab === "insights" && "tab-trigger-active")}
              onClick={() => setWorkspaceTab("insights")}
              disabled={!(insights && selected.index_status === "ready_semantic")}
            >
              Insights
            </button>
            </div>
          </div>

          <div className="mt-6">
            {workspaceTab === "search" && (
              <div>
                {selected.symbol_count > 0 ? (
                  <>
                    <div className="search-wrapper flex gap-3">
                      <div className="relative flex-1">
                        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" />
                        <Input
                          className="pl-10"
                          value={searchQuery}
                          onChange={(e) => setSearchQuery(e.target.value)}
                          placeholder="e.g. UserService.login, parse_token, render…"
                          onKeyDown={(e) => e.key === "Enter" && void handleSearch()}
                        />
                      </div>
                      <Button
                        variant="primary"
                        onClick={() => void handleSearch()}
                        disabled={busy || !searchQuery.trim()}
                      >
                        <Search className="h-4 w-4" />
                        Search
                      </Button>
                    </div>

                    {searchHits.length > 0 && (
                      <div className="mt-4 space-y-2">
                        <p className="text-[12px] text-ink-faint">
                          {searchHits.length} result{searchHits.length !== 1 && "s"}
                        </p>
                        {searchHits.map((hit) => (
                          <SearchHitRow key={hit.symbol_id} hit={hit} />
                        ))}
                      </div>
                    )}
                  </>
                ) : (
                  <EmptyState
                    icon={Search}
                    title="No symbols yet"
                    description="Wait for indexing to finish before searching this project."
                  />
                )}
              </div>
            )}

            {workspaceTab === "context" && accessToken && (
              <>
                <WorkContextPanel
                  accessToken={accessToken}
                  projectId={selected.id}
                  projectName={selected.name}
                />
                <NotionContextPanel accessToken={accessToken} projectId={selected.id} />
              </>
            )}

            {workspaceTab === "insights" && (
              <div>
                {insights && selected.index_status === "ready_semantic" ? (
                  <div className="surface-panel p-6">
                    <GraphInsightsPanel insights={insights} />
                  </div>
                ) : (
                  <EmptyState
                    icon={Sparkles}
                    title="Insights not ready"
                    description="Graph insights appear after full semantic indexing completes."
                  />
                )}
              </div>
            )}
          </div>
        </section>
      )}
    </Container>
  );
}
