"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  Check,
  Download,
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
import { EmptyState, PageHeader } from "@/components/app/app-shell";
import { AgentDownload } from "@/components/app/agent-download";
import { WorkContextPanel } from "@/components/app/work-context-panel";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { Input } from "@/components/ui/input";
import {
  connectProjectFromDevice,
  createPairingCode,
  cancelProjectIndex,
  deleteProject,
  formatApiError,
  getProjectInsights,
  getProjectStatus,
  listAgentDevices,
  listProjects,
  reindexProject,
  revokeAgentDevice,
  searchSymbols,
  type AgentDeviceDetail,
  type DiscoveredRepo,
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

function StepLabel({
  n,
  label,
  state,
}: {
  n: number;
  label: string;
  state: "done" | "active" | "pending";
}) {
  return (
    <div className="flex items-center gap-2.5">
      <div
        className={cn(
          "flex h-6 w-6 shrink-0 items-center justify-center rounded-full font-mono text-[10px] font-bold transition-all",
          state === "done" && "bg-emerald-400/20 text-emerald-300 ring-1 ring-emerald-400/30",
          state === "active" &&
            "bg-prism-cyan text-void shadow-[0_0_12px_rgba(34,211,238,0.6)]",
          state === "pending" && "bg-white/[0.05] text-white/25 ring-1 ring-white/10",
        )}
      >
        {state === "done" ? <Check className="h-3 w-3" /> : n}
      </div>
      <span
        className={cn(
          "font-mono text-[11px] uppercase tracking-wider transition-colors",
          state === "active" && "text-white",
          state === "done" && "text-white/50",
          state === "pending" && "text-white/25",
        )}
      >
        {label}
      </span>
    </div>
  );
}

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
          ? "border-cyan-400/30 bg-cyan-400/[0.06] shadow-[0_0_24px_rgba(34,211,238,0.08)]"
          : "border-white/[0.08] bg-white/[0.02] hover:border-white/[0.13] hover:bg-white/[0.04]",
      )}
    >
      <button type="button" onClick={onClick} className="w-full text-left">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className={cn(
                "flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border",
                selected ? "border-cyan-400/20 bg-cyan-400/10" : "border-white/[0.08] bg-white/[0.04]",
              )}
            >
              <Monitor className={cn("h-4 w-4", selected ? "text-cyan-300" : "text-white/40")} />
            </div>
            <div>
              <p className="font-medium text-sm text-white leading-tight">
                {device.hostname || device.name}
              </p>
              {(os || arch) && (
                <p className="mt-0.5 font-mono text-[10px] text-white/35">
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
                <span className="font-mono text-[10px] text-emerald-300">Online</span>
              </>
            ) : (
              <>
                <div className="dot-offline" />
                <span className="font-mono text-[10px] text-white/30">Offline</span>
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
          className="absolute bottom-3 right-3 flex items-center gap-1 rounded-lg border border-white/[0.08] bg-white/[0.03] px-2 py-1 font-mono text-[9px] uppercase tracking-wider text-white/40 transition-colors hover:border-red-400/30 hover:bg-red-400/[0.06] hover:text-red-200 disabled:opacity-50"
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
          ? "border-emerald-400/20 bg-emerald-400/[0.03]"
          : "border-white/[0.08] bg-white/[0.02] hover:border-cyan-400/20 hover:bg-cyan-400/[0.03]",
      )}
    >
      <div className="flex items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.04] transition-colors group-hover:border-cyan-400/20">
          <FolderGit2 className="h-4 w-4 text-white/40 transition-colors group-hover:text-cyan-300" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="font-medium text-sm text-white truncate">{repo.name}</p>
          <p className="mt-0.5 font-mono text-[10px] text-white/30 truncate">{repo.path}</p>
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
        "rounded-2xl border transition-all duration-200 ease-premium overflow-hidden",
        selected
          ? "border-cyan-400/25 shadow-[0_0_30px_rgba(34,211,238,0.06)]"
          : "border-white/[0.08]",
      )}
      style={
        selected
          ? {
              background:
                "linear-gradient(155deg, rgba(34,211,238,0.05) 0%, rgba(255,255,255,0.02) 100%)",
            }
          : {
              background:
                "linear-gradient(155deg, rgba(255,255,255,0.04) 0%, rgba(255,255,255,0.01) 100%)",
            }
      }
    >
      <button type="button" onClick={onClick} className="w-full p-4 text-left">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className={cn(
                "flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border",
                selected ? "border-cyan-400/20 bg-cyan-400/10" : "border-white/[0.08] bg-white/[0.04]",
              )}
            >
              <GitBranch className={cn("h-4 w-4", selected ? "text-cyan-300" : "text-white/40")} />
            </div>
            <div>
              <p className="font-medium text-sm text-white">{project.name}</p>
              {project.github_repo_full_name && (
                <p className="mt-0.5 font-mono text-[10px] text-white/30">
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

        <div className="mt-3 flex items-center gap-4 font-mono text-[10px] text-white/30">
          <span>{project.file_count.toLocaleString()} files</span>
          <span className="h-px w-4 bg-white/10" />
          <span>{project.symbol_count.toLocaleString()} symbols</span>
          {(project.local_ahead_count ?? 0) > 0 && (
            <>
              <span className="h-px w-4 bg-white/10" />
              <span className="text-amber-300/70">{project.local_ahead_count} local ahead</span>
            </>
          )}
          {(project.semantic_lag ?? 0) > 0 && (
            <>
              <span className="h-px w-4 bg-white/10" />
              <span className="text-white/40">{project.semantic_lag} semantic lag</span>
            </>
          )}
        </div>

        {project.index_status === "indexing_semantic" && (project.enrichment_total ?? 0) > 0 && (
          <div className="mt-3 px-0.5">
            <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
              <div
                className="h-full rounded-full bg-cyan-400 transition-all duration-500"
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
            <p className="mt-1.5 font-mono text-[9px] uppercase tracking-wider text-white/35">
              {enrichmentLabel(project.enrichment_stage)} — {project.enrichment_completed ?? 0}/
              {project.enrichment_total}
              {(project.enrichment_stage === "embeddings" ||
                project.enrichment_stage === "chunk_embeddings" ||
                project.enrichment_stage === "summaries") &&
                (project.enrichment_offset ?? 0) > 0 && (
                  <span className="text-white/25"> · offset {project.enrichment_offset}</span>
                )}
            </p>
          </div>
        )}
      </button>

      {selected && (
        <div className="flex items-center gap-2 border-t border-white/[0.06] px-4 py-3">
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
    <div className="group rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-3 transition-all hover:border-cyan-400/20 hover:bg-cyan-400/[0.03]">
      <div className="flex items-start justify-between gap-3">
        <p className="font-mono text-sm text-cyan-100/90 leading-tight">{hit.qualified_name}</p>
        {hit.source && <span className="badge-muted shrink-0">{hit.source}</span>}
      </div>
      <p className="mt-1 font-mono text-[10px] text-white/35">
        {hit.file_path}
        {hit.start_line ? `:${hit.start_line}` : ""}
      </p>
      {hit.summary && (
        <p className="mt-2 text-[12px] text-white/40 leading-relaxed">{hit.summary}</p>
      )}
    </div>
  );
}

function GraphInsightsPanel({ insights }: { insights: GraphInsights }) {
  const maxEdges = Math.max(...(insights.god_nodes.map((n) => n.edge_count) || [1]));

  return (
    <div className="space-y-8">
      {insights.graph_diff?.summary && insights.graph_diff.summary !== "no changes" && (
        <div className="rounded-xl border border-cyan-400/20 bg-cyan-400/[0.04] px-4 py-3">
          <p className="font-mono text-[11px] text-cyan-200/70">
            <span className="text-white/40">Last sync · </span>
            {insights.graph_diff.summary}
          </p>
        </div>
      )}

      {insights.god_nodes.length > 0 && (
        <div>
          <div className="mb-4 flex items-center gap-2">
            <Network className="h-4 w-4 text-prism-cyan/70" />
            <h3 className="font-mono text-[10px] uppercase tracking-widest text-white/40">
              Hub Symbols
            </h3>
          </div>
          <div className="space-y-2.5">
            {insights.god_nodes.slice(0, 6).map((node, i) => (
              <div key={node.symbol_id} className="flex items-center gap-3">
                <span className="w-4 shrink-0 text-right font-mono text-[10px] text-white/20">
                  {i + 1}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="font-mono text-xs text-white/70 truncate">{node.qualified_name}</p>
                  <div className="mt-1 h-1 rounded-full bg-white/[0.05]">
                    <div
                      className="insight-bar h-full rounded-full transition-all duration-500"
                      style={{ width: `${Math.max(4, (node.edge_count / maxEdges) * 100)}%` }}
                    />
                  </div>
                </div>
                <span className="shrink-0 font-mono text-[10px] text-white/30">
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
            <Layers className="h-4 w-4 text-prism-violet/70" />
            <h3 className="font-mono text-[10px] uppercase tracking-widest text-white/40">
              Communities
            </h3>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {insights.communities.slice(0, 6).map((c) => (
              <div key={c.community_id} className="community-chip">
                <p className="font-display text-[13px] font-medium text-white/80">{c.label}</p>
                <p className="mt-1 font-mono text-[10px] text-white/35">
                  {c.symbol_count} symbols
                </p>
                {c.top_symbols.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {c.top_symbols.slice(0, 3).map((s) => (
                      <span
                        key={s}
                        className="rounded-md bg-white/[0.05] px-1.5 py-0.5 font-mono text-[9px] text-white/40"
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
            <Sparkles className="h-4 w-4 text-prism-magenta/70" />
            <h3 className="font-mono text-[10px] uppercase tracking-widest text-white/40">
              Surprising Connections
            </h3>
          </div>
          <div className="space-y-2">
            {insights.surprising_connections.slice(0, 4).map((conn, i) => (
              <div key={i} className="connection-arrow">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-mono text-[11px] text-cyan-200/80 truncate">
                    {conn.from_name.split(".").pop() ?? conn.from_name}
                  </span>
                  <ArrowRight className="h-3 w-3 shrink-0 text-white/20" />
                  <span className="font-mono text-[11px] text-violet-200/80 truncate">
                    {conn.to_name.split(".").pop() ?? conn.to_name}
                  </span>
                </div>
                {conn.why && (
                  <p className="mt-2 text-[11px] leading-relaxed text-white/35">{conn.why}</p>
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
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pairingCode, setPairingCode] = useState<string | null>(null);
  const [pairingExpires, setPairingExpires] = useState<string | null>(null);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<SearchHit[]>([]);
  const [insights, setInsights] = useState<GraphInsights | null>(null);
  const [busy, setBusy] = useState(false);

  const loadAll = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [projectData, deviceData] = await Promise.all([
        listProjects(accessToken),
        listAgentDevices(accessToken),
      ]);
      setProjects(projectData);
      setDevices(deviceData);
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

  const handleCreatePairingCode = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const result = await createPairingCode(accessToken);
      setPairingCode(result.code);
      setPairingExpires(new Date(result.expires_at).toLocaleTimeString());
    } catch (err) {
      setError(formatApiError(err, "Could not create pairing code"));
    } finally {
      setBusy(false);
    }
  };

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

  /* step states */
  const hasDevices = devices.length > 0;
  const hasProjects = projects.length > 0;

  const step1State = "done" as const; // always done (agent install)
  const step2State = hasDevices ? "done" : "active";
  const step3State = hasDevices ? (hasProjects ? "done" : "active") : "pending";

  return (
    <Container className="py-10 sm:py-12">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-widest text-prism-cyan/60">
            Intelligence
          </p>
          <h1 className="mt-1.5 font-display text-2xl font-bold tracking-tight sm:text-3xl">
            <span className="text-gradient-cyan">Code Intelligence</span>
          </h1>
          <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-white/45">
            Pair your computer, pick a repository, and let Prism index your entire codebase — no
            terminal needed.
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

      {/* Stats bar */}
      {!loading && (projects.length > 0 || devices.length > 0) && (
        <div className="mt-6 flex flex-wrap gap-6">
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
              <p className="font-display text-xl font-bold text-white">{stat.value}</p>
              <p className="mt-0.5 font-mono text-[9px] uppercase tracking-widest text-white/30">
                {stat.label}
              </p>
            </div>
          ))}
        </div>
      )}

      {error && (
        <div className="mt-6 flex items-start gap-3 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3">
          <p className="text-sm text-red-200/90">{error}</p>
        </div>
      )}

      {/* ── STEP WIZARD ─────────────────────────────────────── */}
      <div className="mt-10">
        {/* Step headers */}
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <StepLabel n={1} label="Install Agent" state={step1State} />
          <ArrowRight className="h-3.5 w-3.5 shrink-0 text-white/15 hidden sm:block" />
          <StepLabel n={2} label="Connect computer" state={step2State} />
          <ArrowRight className="h-3.5 w-3.5 shrink-0 text-white/15 hidden sm:block" />
          <StepLabel n={3} label="Index a repository" state={step3State} />
        </div>

        {/* Step panels */}
        <div className="mt-6 grid gap-5 lg:grid-cols-2">
          {/* Step 1: Download */}
          <div className="card-elevated p-5">
            <div className="flex items-center gap-3 mb-4">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-emerald-400/20 bg-emerald-400/[0.08]">
                <Download className="h-4 w-4 text-emerald-300" />
              </div>
              <div>
                <p className="font-mono text-[9px] uppercase tracking-wider text-white/30">Step 1</p>
                <h2 className="font-display text-[15px] font-semibold text-white">Install Prism Agent</h2>
              </div>
            </div>
            <AgentDownload />
          </div>

          {/* Step 2: Pair */}
          <div className="card-elevated p-5">
            <div className="flex items-center gap-3 mb-4">
              <div
                className={cn(
                  "flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border",
                  hasDevices
                    ? "border-emerald-400/20 bg-emerald-400/[0.08]"
                    : "border-cyan-400/20 bg-cyan-400/[0.08]",
                )}
              >
                <Monitor
                  className={cn(
                    "h-4 w-4",
                    hasDevices ? "text-emerald-300" : "text-cyan-300",
                  )}
                />
              </div>
              <div>
                <p className="font-mono text-[9px] uppercase tracking-wider text-white/30">Step 2</p>
                <h2 className="font-display text-[15px] font-semibold text-white">
                  Connect your computer
                </h2>
              </div>
            </div>
            <p className="mb-4 text-sm text-white/45">
              Generate a code, then enter it in Prism Agent to link your computer.
            </p>
            <Button variant="cyan" size="sm" onClick={() => void handleCreatePairingCode()} disabled={busy}>
              Generate pairing code
            </Button>
            {pairingCode && (
              <div className="mt-4 rounded-xl border border-cyan-400/20 bg-cyan-400/[0.05] p-4 text-center">
                <p className="font-mono text-[9px] uppercase tracking-wider text-white/35">
                  Enter in Prism Agent
                </p>
                <p className="mt-2 font-display text-4xl font-bold tracking-[0.25em] text-cyan-100 tabular-nums">
                  {pairingCode}
                </p>
                {pairingExpires && (
                  <p className="mt-2 font-mono text-[9px] text-white/25">
                    Expires at {pairingExpires}
                  </p>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* ── DEVICES ─────────────────────────────────────────── */}
      <section className="mt-10">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="font-display text-lg font-semibold text-white">Your computers</h2>
          <span className="badge-muted">{devices.length}</span>
        </div>

        {loading ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {[0, 1].map((i) => (
              <div key={i} className="skeleton h-20 rounded-2xl" />
            ))}
          </div>
        ) : devices.length === 0 ? (
          <EmptyState
            icon={Monitor}
            title="No computers connected yet"
            description="Install Prism Agent and enter your pairing code."
          />
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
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
        )}
      </section>

      {/* ── REPO PICKER ─────────────────────────────────────── */}
      {selectedDevice && (
        <section className="mt-10">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2 className="font-display text-lg font-semibold text-white">
                Repositories on {selectedDevice.hostname || selectedDevice.name}
              </h2>
              <p className="mt-1 text-sm text-white/40">Click a repo to start indexing.</p>
            </div>
          </div>

          {!selectedDevice.is_online && repos.length === 0 ? (
            <div className="rounded-xl border border-amber-400/20 bg-amber-400/[0.06] px-4 py-3">
              <p className="text-sm text-amber-200/80">
                Computer is offline — open Prism Agent to bring it online. If heartbeats fail,
                check that the API URL in the agent matches your tunnel and that cloudflared is
                running.
              </p>
            </div>
          ) : repos.length === 0 ? (
            <EmptyState
              icon={FolderGit2}
              title="No repositories found"
              description="Prism Agent scans common project folders. Heartbeat refreshes every 15 seconds."
            />
          ) : (
            <div className="space-y-4">
              {!selectedDevice.is_online && (
                <div className="rounded-xl border border-amber-400/20 bg-amber-400/[0.06] px-4 py-3">
                  <p className="text-sm text-amber-200/80">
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
        </section>
      )}

      {/* ── INDEXED PROJECTS ────────────────────────────────── */}
      <section className="mt-10">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="font-display text-lg font-semibold text-white">Indexed projects</h2>
          {projects.length > 0 && <span className="badge-muted">{projects.length}</span>}
        </div>

        {loading ? (
          <div className="space-y-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className="skeleton h-24 rounded-2xl" />
            ))}
          </div>
        ) : projects.length === 0 ? (
          <EmptyState
            icon={GitBranch}
            title="No repositories indexed yet"
            description="Pick a repository from above to start code intelligence indexing."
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

      {selected && accessToken && (
        <WorkContextPanel accessToken={accessToken} projectId={selected.id} />
      )}

      {/* ── SEARCH ──────────────────────────────────────────── */}
      {selected && selected.symbol_count > 0 && (
        <section className="mt-10">
          <div className="mb-4">
            <h2 className="font-display text-lg font-semibold text-white">Symbol search</h2>
            <p className="mt-1 text-sm text-white/40">
              Searching <span className="text-white/60">{selected.name}</span> · hybrid (semantic +
              lexical)
            </p>
          </div>

          <div className="search-wrapper flex gap-3">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/25" />
              <Input
                className="pl-10"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="e.g. UserService.login, parse_token, render…"
                onKeyDown={(e) => e.key === "Enter" && void handleSearch()}
              />
            </div>
            <Button variant="cyan" onClick={() => void handleSearch()} disabled={busy || !searchQuery.trim()}>
              <Search className="h-4 w-4" />
              Search
            </Button>
          </div>

          {searchHits.length > 0 && (
            <div className="mt-4 space-y-2">
              <p className="font-mono text-[10px] text-white/30">
                {searchHits.length} result{searchHits.length !== 1 && "s"}
              </p>
              {searchHits.map((hit) => (
                <SearchHitRow key={hit.symbol_id} hit={hit} />
              ))}
            </div>
          )}
        </section>
      )}

      {/* ── GRAPH INSIGHTS ──────────────────────────────────── */}
      {selected && insights && selected.index_status === "ready_semantic" && (
        <section className="mt-10">
          <div className="mb-6 flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-prism-violet/20 bg-prism-violet/10">
              <Sparkles className="h-4 w-4 text-prism-violet" />
            </div>
            <div>
              <h2 className="font-display text-lg font-semibold text-white">Graph Insights</h2>
              <p className="text-[12px] text-white/35">
                AI-powered structural analysis of {selected.name}
              </p>
            </div>
          </div>

          <div className="card-elevated p-6">
            <GraphInsightsPanel insights={insights} />
          </div>
        </section>
      )}
    </Container>
  );
}
