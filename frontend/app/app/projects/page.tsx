"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import {
  ArrowRight,
  Check,
  ChevronDown,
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
  Loader2,
} from "lucide-react";
import { EmptyState, LoadingState } from "@/components/app/app-shell";
import { NotionContextPanel } from "@/components/app/notion-context-panel";
import { WorkContextPanel } from "@/components/app/work-context-panel";
import { useAuth } from "@/components/providers/auth-provider";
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
  getOverlayStatus,
  listAgentDevices,
  listConnectors,
  listGitHubRepos,
  listProjects,
  reindexProject,
  reenrichProjectContext,
  revokeAgentDevice,
  searchSymbols,
  type AgentDeviceDetail,
  type ConnectorStatus,
  type DiscoveredRepo,
  type GitHubRepo,
  type Project,
  type OverlayStatus,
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
  chunk_contexts: "Generating chunk context",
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
        "relative w-full rounded-xl border p-4 text-left shadow-card transition-colors",
        selected
          ? "border-brand/40 bg-brand/[0.05]"
          : "border-line bg-surface hover:bg-elevated",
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

function shortenPath(path: string): string {
  const normalized = path.replace(/\\/g, "/");
  const parts = normalized.split("/").filter(Boolean);
  if (parts.length <= 3) return path;
  return `…/${parts.slice(-2).join("/")}`;
}

const LOCAL_PAGE_SIZE = 32;
const GH_PAGE_SIZE = 100;

function RepoPickerShell({
  query,
  onQueryChange,
  total,
  shown,
  placeholder,
  onReachEnd,
  hasMore,
  loadingMore,
  children,
}: {
  query: string;
  onQueryChange: (v: string) => void;
  total: number;
  shown: number;
  placeholder: string;
  onReachEnd?: () => void;
  hasMore?: boolean;
  loadingMore?: boolean;
  children: React.ReactNode;
}) {
  const listRef = useRef<HTMLUListElement>(null);
  const sentinelRef = useRef<HTMLLIElement>(null);

  useEffect(() => {
    if (!onReachEnd || !hasMore) return;
    const root = listRef.current;
    const sentinel = sentinelRef.current;
    if (!root || !sentinel) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) onReachEnd();
      },
      { root, rootMargin: "120px", threshold: 0 },
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [onReachEnd, hasMore, shown, children]);

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge">
      <div className="relative border-b border-line bg-elevated/50 px-3 py-3">
        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-px bg-gradient-to-r from-transparent via-brand/25 to-transparent" />
        <div className="flex items-center gap-3">
          <div className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
            <input
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
              placeholder={placeholder}
              className="premium-input h-10 border-line/80 bg-surface pl-9 text-[13px] shadow-none"
              aria-label="Filter repositories"
            />
          </div>
          <span className="shrink-0 rounded-md border border-line bg-surface px-2 py-1 text-[11px] font-medium tabular-nums text-ink-muted">
            {shown === total ? `${total}` : `${shown} / ${total}`}
          </span>
        </div>
      </div>
      <ul
        ref={listRef}
        className="max-h-[min(60vh,520px)] divide-y divide-line/80 overflow-y-auto overscroll-contain"
      >
        {children}
        {(hasMore || loadingMore) && (
          <li
            ref={sentinelRef}
            className="flex items-center justify-center gap-2 px-4 py-3 text-[12px] text-ink-faint"
          >
            {loadingMore ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Loading more…
              </>
            ) : (
              "Scroll for more"
            )}
          </li>
        )}
      </ul>
    </div>
  );
}

function LocalRepoRow({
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
    <li
      className={cn(
        "group flex items-center gap-3 px-3.5 py-2.5 transition-colors cv-auto",
        alreadyIndexed ? "bg-emerald-500/[0.04]" : "hover:bg-elevated/80",
      )}
    >
      <div
        className={cn(
          "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border",
          alreadyIndexed ? "border-emerald-500/20 bg-emerald-500/10" : "border-line bg-canvas",
        )}
      >
        <FolderGit2
          className={cn(
            "h-3.5 w-3.5",
            alreadyIndexed ? "text-emerald-600 dark:text-emerald-300" : "text-ink-muted",
          )}
        />
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-[13px] font-medium tracking-tight text-ink">{repo.name}</p>
        <p className="truncate font-mono text-[11px] text-ink-faint" title={repo.path}>
          {shortenPath(repo.path)}
        </p>
      </div>
      {alreadyIndexed ? (
        <span className="badge-emerald shrink-0 text-[10px]">
          <Check className="mr-1 h-3 w-3" />
          Indexed
        </span>
      ) : (
        <Button
          variant="primary"
          size="sm"
          onClick={onIndex}
          disabled={busy}
          className="h-8 shrink-0 px-2.5 opacity-90 transition group-hover:opacity-100"
        >
          Index
        </Button>
      )}
    </li>
  );
}

function LocalRepoGroup({
  name,
  items,
  onIndex,
  busy,
  indexedPaths,
}: {
  name: string;
  items: DiscoveredRepo[];
  onIndex: (repo: DiscoveredRepo) => void;
  busy: boolean;
  indexedPaths: Set<string>;
}) {
  const [open, setOpen] = useState(false);
  if (items.length === 1) {
    const repo = items[0];
    return (
      <LocalRepoRow
        repo={repo}
        onIndex={() => onIndex(repo)}
        busy={busy}
        alreadyIndexed={indexedPaths.has(repo.path)}
      />
    );
  }

  const indexedCount = items.filter((r) => indexedPaths.has(r.path)).length;

  return (
    <li className="cv-auto">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-elevated/80"
      >
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-canvas">
          <FolderGit2 className="h-3.5 w-3.5 text-ink-muted" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[13px] font-medium tracking-tight text-ink">{name}</p>
          <p className="text-[11px] text-ink-faint">
            {items.length} locations
            {indexedCount > 0 ? ` · ${indexedCount} indexed` : ""}
          </p>
        </div>
        <ChevronDown
          className={cn(
            "h-4 w-4 shrink-0 text-ink-faint transition-transform duration-200",
            open && "rotate-180",
          )}
        />
      </button>
      {open && (
        <ul className="border-t border-line/70 bg-elevated/30">
          {items.map((repo) => (
            <LocalRepoRow
              key={repo.path}
              repo={repo}
              onIndex={() => onIndex(repo)}
              busy={busy}
              alreadyIndexed={indexedPaths.has(repo.path)}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

function GitHubRepoRow({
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
    <li
      className={cn(
        "group flex items-center gap-3 px-3.5 py-2.5 transition-colors cv-auto",
        alreadyIndexed ? "bg-emerald-500/[0.04]" : "hover:bg-elevated/80",
      )}
    >
      <div
        className={cn(
          "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border",
          alreadyIndexed ? "border-emerald-500/20 bg-emerald-500/10" : "border-line bg-canvas",
        )}
      >
        <GithubIcon
          className={cn(
            "h-3.5 w-3.5",
            alreadyIndexed ? "text-emerald-600 dark:text-emerald-300" : "text-ink-muted",
          )}
        />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-2">
          <p className="truncate text-[13px] font-medium tracking-tight text-ink">{repo.name}</p>
          {repo.private && <span className="badge-muted shrink-0 text-[10px]">Private</span>}
        </div>
        <p className="truncate text-[11px] text-ink-faint" title={repo.full_name}>
          {repo.full_name}
        </p>
      </div>
      {alreadyIndexed ? (
        <span className="badge-emerald shrink-0 text-[10px]">
          <Check className="mr-1 h-3 w-3" />
          Indexed
        </span>
      ) : (
        <Button
          variant="primary"
          size="sm"
          onClick={onIndex}
          disabled={busy}
          className="h-8 shrink-0 px-2.5 opacity-90 transition group-hover:opacity-100"
        >
          Index
        </Button>
      )}
    </li>
  );
}

function ProjectCard({
  project,
  selected,
  onClick,
  onReindex,
  onReenrichContext,
  onCancel,
  onDelete,
  busy,
  isAdmin,
  overlayStatus,
}: {
  project: Project;
  selected: boolean;
  onClick: () => void;
  onReindex: () => void;
  onReenrichContext: () => void;
  onCancel: () => void;
  onDelete: () => void;
  busy: boolean;
  isAdmin: boolean;
  overlayStatus?: OverlayStatus | null;
}) {
  const mode = modeLabel(project);
  const statusLabel = STATUS_LABELS[project.index_status] ?? project.index_status;
  const indexing = isIndexing(project.index_status);
  const canReenrichContext =
    !indexing &&
    (project.index_status === "ready_semantic" || project.index_status === "ready_structural");

  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl border shadow-card transition-colors",
        selected ? "border-brand/30 bg-brand-soft/40" : "border-line bg-surface hover:bg-elevated",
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
              Parent: {statusLabel}
            </span>
            {overlayStatus && (
              <span className="badge-muted">
                Your overlay: {overlayStatus.file_count ?? overlayStatus.ahead_count} files ·{" "}
                {overlayStatus.status}
              </span>
            )}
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
                project.enrichment_stage === "chunk_contexts" ||
                project.enrichment_stage === "summaries") &&
                (project.enrichment_offset ?? 0) > 0 && (
                  <span className="text-ink-faint"> · offset {project.enrichment_offset}</span>
                )}
            </p>
          </div>
        )}
      </button>

      {selected && isAdmin && (
        <div className="flex items-center gap-2 border-t border-line px-4 py-3">
          {indexing && (
            <Button variant="ghost" size="sm" onClick={onCancel} disabled={busy}>
              <RotateCcw className="h-3.5 w-3.5" />
              Stop indexing
            </Button>
          )}
          {canReenrichContext && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onReenrichContext}
              disabled={busy}
              title="Regenerate LLM chunk context and re-embed — no agent rescan"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Re-enrich context
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={onReindex} disabled={busy || indexing}>
            <RotateCcw className="h-3.5 w-3.5" />
            Reindex
          </Button>
          <Button variant="danger" size="sm" onClick={onDelete} disabled={busy}>
            <Trash2 className="h-3.5 w-3.5" />
            Remove
          </Button>
        </div>
      )}
      {selected && !isAdmin && !overlayStatus && (
        <div className="border-t border-line px-4 py-3 text-[12.5px] text-ink-muted">
          Pair your agent to index local changes.{" "}
          <Link href="/app/connections" className="font-medium text-brand hover:underline">
            Open connections
          </Link>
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
  const { user } = useAuth();
  const isAdmin = user?.team?.role === "owner" || user?.team?.role === "admin" || !user?.team;
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [gitHubRepos, setGitHubRepos] = useState<GitHubRepo[]>([]);
  const [gitHubConnected, setGitHubConnected] = useState(false);
  const [githubLoading, setGithubLoading] = useState(false);
  const [githubLoadingMore, setGithubLoadingMore] = useState(false);
  const [githubError, setGithubError] = useState<string | null>(null);
  const [githubPage, setGithubPage] = useState(1);
  const [githubHasMore, setGithubHasMore] = useState(false);
  const [localVisible, setLocalVisible] = useState(LOCAL_PAGE_SIZE);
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
  const [repoFilter, setRepoFilter] = useState("");
  const [hideIndexed, setHideIndexed] = useState(true);
  const [overlayByProject, setOverlayByProject] = useState<Record<string, OverlayStatus | null>>({});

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
      const overlays = await Promise.all(
        projectData.map(async (project) => {
          const status = await getOverlayStatus(accessToken, project.id).catch(() => null);
          return [project.id, status] as const;
        }),
      );
      setOverlayByProject(Object.fromEntries(overlays));
      
      const ghConnected = connectorData.some(c => c.provider === "github" && c.connected);
      setGitHubConnected(ghConnected);
      
      if (ghConnected && isAdmin) {
        setGithubLoading(true);
        setGithubError(null);
        setGithubPage(1);
        listGitHubRepos(accessToken, { page: 1, per_page: GH_PAGE_SIZE })
          .then((batch) => {
            setGitHubRepos(batch);
            setGithubHasMore(batch.length >= GH_PAGE_SIZE);
            setGithubPage(1);
          })
          .catch((err) => {
            setGitHubRepos([]);
            setGithubHasMore(false);
            setGithubError(formatApiError(err, "Failed to load GitHub repos"));
          })
          .finally(() => setGithubLoading(false));
      } else {
        setGitHubRepos([]);
        setGithubHasMore(false);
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
  }, [accessToken, selectedDeviceId, selectedId, isAdmin]);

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
        void getOverlayStatus(accessToken, selectedId)
          .then((status) =>
            setOverlayByProject((prev) => ({ ...prev, [selectedId]: status })),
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
        ...(repo.remote_url ? { remote_url: repo.remote_url } : {}),
      });
      setProjects((prev) =>
        prev.some((row) => row.id === project.id) ? prev : [project, ...prev],
      );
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
      setProjects((prev) =>
        prev.some((row) => row.id === project.id) ? prev : [project, ...prev],
      );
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

  const handleReenrichContext = async (projectId: string) => {
    if (!accessToken) return;
    setBusy(true);
    try {
      const updated = await reenrichProjectContext(accessToken, projectId);
      setProjects((prev) => prev.map((p) => (p.id === projectId ? updated : p)));
    } catch (err) {
      setError(formatApiError(err, "Failed to re-enrich context"));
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
  const indexedPaths = useMemo(
    () => new Set(projects.map((p) => p.host_root_path).filter(Boolean) as string[]),
    [projects],
  );
  const indexedGitHubRepos = useMemo(
    () => new Set(projects.map((p) => p.github_repo_full_name).filter(Boolean) as string[]),
    [projects],
  );

  const filteredLocalRepos = useMemo(() => {
    const q = repoFilter.trim().toLowerCase();
    return repos
      .filter((repo) => {
        const indexed = indexedPaths.has(repo.path);
        if (hideIndexed && indexed) return false;
        if (!q) return true;
        return (
          repo.name.toLowerCase().includes(q) ||
          repo.path.toLowerCase().includes(q)
        );
      })
      .sort((a, b) => {
        const ai = indexedPaths.has(a.path) ? 1 : 0;
        const bi = indexedPaths.has(b.path) ? 1 : 0;
        if (ai !== bi) return ai - bi;
        return a.name.localeCompare(b.name);
      });
  }, [repos, repoFilter, hideIndexed, indexedPaths]);

  const localGroups = useMemo(() => {
    const map = new Map<string, DiscoveredRepo[]>();
    for (const repo of filteredLocalRepos) {
      const list = map.get(repo.name) ?? [];
      list.push(repo);
      map.set(repo.name, list);
    }
    return Array.from(map.entries()).map(([name, items]) => ({ name, items }));
  }, [filteredLocalRepos]);

  const visibleLocalGroups = useMemo(
    () => localGroups.slice(0, localVisible),
    [localGroups, localVisible],
  );

  useEffect(() => {
    setLocalVisible(LOCAL_PAGE_SIZE);
  }, [repoFilter, hideIndexed, selectedDeviceId]);

  const loadMoreLocal = useCallback(() => {
    setLocalVisible((n) => Math.min(n + LOCAL_PAGE_SIZE, localGroups.length));
  }, [localGroups.length]);

  const loadMoreGitHub = useCallback(async () => {
    if (!accessToken || !gitHubConnected || githubLoadingMore || !githubHasMore) return;
    setGithubLoadingMore(true);
    try {
      const next = githubPage + 1;
      const batch = await listGitHubRepos(accessToken, { page: next, per_page: GH_PAGE_SIZE });
      setGitHubRepos((prev) => {
        const seen = new Set(prev.map((r) => r.id));
        const merged = [...prev];
        for (const row of batch) {
          if (!seen.has(row.id)) merged.push(row);
        }
        return merged;
      });
      setGithubPage(next);
      setGithubHasMore(batch.length >= GH_PAGE_SIZE);
    } catch (err) {
      setGithubError(formatApiError(err, "Failed to load more GitHub repos"));
      setGithubHasMore(false);
    } finally {
      setGithubLoadingMore(false);
    }
  }, [accessToken, gitHubConnected, githubLoadingMore, githubHasMore, githubPage]);

  const filteredGitHubRepos = useMemo(() => {
    const q = repoFilter.trim().toLowerCase();
    return gitHubRepos
      .filter((repo) => {
        const indexed = indexedGitHubRepos.has(repo.full_name);
        if (hideIndexed && indexed) return false;
        if (!q) return true;
        return (
          repo.name.toLowerCase().includes(q) ||
          repo.full_name.toLowerCase().includes(q)
        );
      })
      .sort((a, b) => {
        const ai = indexedGitHubRepos.has(a.full_name) ? 1 : 0;
        const bi = indexedGitHubRepos.has(b.full_name) ? 1 : 0;
        if (ai !== bi) return ai - bi;
        return a.name.localeCompare(b.name);
      });
  }, [gitHubRepos, repoFilter, hideIndexed, indexedGitHubRepos]);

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

        <div
          className="tab-list mb-6 shadow-card"
          data-cols="2"
          style={{ ["--tab-i" as string]: sourceTab === "local" ? 0 : 1 }}
        >
          <span className="tab-pill" aria-hidden />
          <button
            type="button"
            className={cn("tab-trigger", sourceTab === "local" && "tab-trigger-active")}
            onClick={() => {
              setSourceTab("local");
              setRepoFilter("");
            }}
          >
            <Monitor className="mr-1.5 inline h-3.5 w-3.5" />
            Local agent
          </button>
          <button
            type="button"
            className={cn("tab-trigger", sourceTab === "github" && "tab-trigger-active")}
            onClick={() => {
              setSourceTab("github");
              setRepoFilter("");
            }}
          >
            <GithubIcon className="mr-1.5 inline h-3.5 w-3.5" />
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
                    <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-medium tracking-tight text-ink">
                          Repositories on {selectedDevice.hostname || selectedDevice.name}
                        </h3>
                        <p className="mt-1 text-[12px] text-ink-muted">
                          All discovered repos from this computer. Scroll to load more; duplicate names
                          are grouped.
                        </p>
                      </div>
                      <label className="flex cursor-pointer items-center gap-2 text-[12px] text-ink-muted">
                        <input
                          type="checkbox"
                          checked={hideIndexed}
                          onChange={(e) => setHideIndexed(e.target.checked)}
                          className="h-3.5 w-3.5 rounded border-line accent-[rgb(var(--brand))]"
                        />
                        Hide indexed
                      </label>
                    </div>

                    {!selectedDevice.is_online && repos.length === 0 ? (
                      <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 dark:border-amber-500/30 dark:bg-amber-500/10">
                        <p className="text-sm text-amber-800 dark:text-amber-200">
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
                      <div className="space-y-3">
                        {!selectedDevice.is_online && (
                          <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 dark:border-amber-500/30 dark:bg-amber-500/10">
                            <p className="text-sm text-amber-800 dark:text-amber-200">
                              Showing last known repositories — bring the agent online to index.
                            </p>
                          </div>
                        )}
                        <RepoPickerShell
                          query={repoFilter}
                          onQueryChange={setRepoFilter}
                          total={localGroups.length}
                          shown={visibleLocalGroups.length}
                          placeholder="Filter by name or path…"
                          hasMore={visibleLocalGroups.length < localGroups.length}
                          onReachEnd={loadMoreLocal}
                        >
                          {localGroups.length === 0 ? (
                            <li className="px-4 py-10 text-center text-[13px] text-ink-muted">
                              No repositories match this filter.
                            </li>
                          ) : (
                            visibleLocalGroups.map((group) => (
                              <LocalRepoGroup
                                key={group.name}
                                name={group.name}
                                items={group.items}
                                onIndex={(repo) => void handleIndexRepo(repo)}
                                busy={busy || !selectedDevice.is_online}
                                indexedPaths={indexedPaths}
                              />
                            ))
                          )}
                        </RepoPickerShell>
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
                  {isAdmin ? "GitHub not connected" : "Team GitHub is not connected"}
                </h3>
                <p className="mt-2 text-sm text-ink-muted">
                  {isAdmin
                    ? "Connect your GitHub account to browse and index repositories."
                    : "Ask a team admin to connect GitHub and index the shared repository."}
                </p>
                {isAdmin && (
                  <Link href="/app/connections">
                    <Button variant="primary" size="sm" className="mt-4">
                      <ArrowRight className="h-3.5 w-3.5" />
                      Connect GitHub
                    </Button>
                  </Link>
                )}
              </div>
            ) : !isAdmin ? (
              <div className="card-elevated p-6 text-center">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-canvas">
                  <GithubIcon className="h-5 w-5 text-ink-muted" />
                </div>
                <h3 className="mt-4 font-display text-base font-semibold text-ink">
                  Team GitHub is connected
                </h3>
                <p className="mt-2 text-sm text-ink-muted">
                  A team admin indexes shared repositories. Pair your agent under Local to overlay
                  your working copy.
                </p>
              </div>
            ) : (
              <div>
                <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-medium tracking-tight text-ink">GitHub repositories</h3>
                    <p className="mt-1 text-[12px] text-ink-muted">
                      Filter the list, then index what you need.
                    </p>
                  </div>
                  <label className="flex cursor-pointer items-center gap-2 text-[12px] text-ink-muted">
                    <input
                      type="checkbox"
                      checked={hideIndexed}
                      onChange={(e) => setHideIndexed(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-line accent-[rgb(var(--brand))]"
                    />
                    Hide indexed
                  </label>
                </div>

                {githubLoading ? (
                  <div className="overflow-hidden rounded-xl border border-line">
                    {[0, 1, 2, 3, 4].map((i) => (
                      <div key={i} className="skeleton h-12 border-b border-line last:border-0" />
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
                  <RepoPickerShell
                    query={repoFilter}
                    onQueryChange={setRepoFilter}
                    total={
                      hideIndexed
                        ? gitHubRepos.filter((r) => !indexedGitHubRepos.has(r.full_name)).length
                        : gitHubRepos.length
                    }
                    shown={filteredGitHubRepos.length}
                    placeholder="Filter by name or owner/repo…"
                    hasMore={githubHasMore && !repoFilter.trim()}
                    loadingMore={githubLoadingMore}
                    onReachEnd={() => void loadMoreGitHub()}
                  >
                    {filteredGitHubRepos.length === 0 ? (
                      <li className="px-4 py-10 text-center text-[13px] text-ink-muted">
                        No repositories match this filter.
                      </li>
                    ) : (
                      filteredGitHubRepos.map((repo) => (
                        <GitHubRepoRow
                          key={repo.id}
                          repo={repo}
                          onIndex={() => void handleIndexGitHubRepo(repo)}
                          busy={busy}
                          alreadyIndexed={indexedGitHubRepos.has(repo.full_name)}
                        />
                      ))
                    )}
                  </RepoPickerShell>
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
                onReenrichContext={() => void handleReenrichContext(project.id)}
                onCancel={() => void handleCancel(project.id)}
                onDelete={() => void handleDelete(project.id)}
                busy={busy}
                isAdmin={isAdmin}
                overlayStatus={overlayByProject[project.id] ?? null}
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
            <div className="tab-list shadow-card">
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
