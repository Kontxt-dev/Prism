"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, MessageSquare, RefreshCw, Search, Sparkles, X } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  formatApiError,
  getGptSessionDetail,
  listGptSessions,
  listProjects,
  type GptSessionDetail,
  type GptSessionItem,
  type Project,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 20;

const STATUS_META: Record<string, { label: string; className: string }> = {
  open: { label: "Open", className: "badge-muted" },
  completed: { label: "Completed", className: "badge-emerald" },
  abandoned: { label: "Abandoned", className: "badge-muted opacity-60" },
};

function ProviderIcon({ provider }: { provider: string }) {
  if (provider === "claude") {
    return <Sparkles className="h-3.5 w-3.5 text-emerald-600" />;
  }
  return <MessageSquare className="h-3.5 w-3.5 text-emerald-600" />;
}

function SessionCard({
  session,
  projectName,
  onOpen,
}: {
  session: GptSessionItem;
  projectName: string;
  onOpen: () => void;
}) {
  const meta = STATUS_META[session.status] ?? { label: session.status, className: "badge-muted" };
  return (
    <button
      type="button"
      onClick={onOpen}
      className="card-elevated w-full space-y-3 rounded-2xl p-5 text-left transition hover:border-line-strong"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface">
            <ProviderIcon provider={session.provider} />
          </div>
          <div>
            <p className="text-[12px] font-medium capitalize text-ink-soft">{session.provider}</p>
            <p className="text-[11px] text-ink-muted">{projectName}</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {session.sync_method && (
            <span className="badge-muted text-[10px]">{session.sync_method}</span>
          )}
          <span className={cn(meta.className, "text-[10px]")}>{meta.label}</span>
        </div>
      </div>

      <div>
        <p className="text-[12px] font-medium text-ink-muted">Question</p>
        <p className="mt-1 text-sm leading-relaxed text-ink">{session.query_text}</p>
      </div>

      {session.response_summary ? (
        <div className="border-t border-line pt-3">
          <p className="text-[12px] font-medium text-ink-muted">Answer</p>
          <p className="mt-1 line-clamp-4 whitespace-pre-wrap text-sm leading-relaxed text-ink-soft">
            {session.response_summary}
          </p>
        </div>
      ) : (
        <div className="border-t border-line pt-3">
          <p className="text-xs text-ink-faint">No answer synced back yet.</p>
        </div>
      )}

      <p className="text-[11px] text-ink-muted">
        {new Date(session.created_at).toLocaleString()}
        {session.completed_at ? ` → completed ${new Date(session.completed_at).toLocaleString()}` : ""}
        <span className="ml-2 text-ink-faint">Click for evidence & injected prompt</span>
      </p>
    </button>
  );
}

function SessionDetailPanel({
  detail,
  projectName,
  onClose,
  loading,
}: {
  detail: GptSessionDetail | null;
  projectName: string;
  onClose: () => void;
  loading: boolean;
}) {
  const [tab, setTab] = useState<"evidence" | "inject">("evidence");
  const [copied, setCopied] = useState(false);

  if (!detail && !loading) return null;
  const symbols = detail?.retrieved_context?.symbols ?? [];
  const warnings = detail?.retrieved_context?.warnings ?? [];
  const facts = detail?.facts ?? [];
  const confidence = detail?.retrieved_context?.confidence;
  const pack = detail?.retrieved_context?.pack;
  const definitions = pack?.definitions ?? [];
  const uncovered =
    pack?.coverage?.uncovered_entities ??
    detail?.retrieved_context?.answerability?.missing_entities ??
    [];
  const diagnostics = detail?.retrieved_context?.retrieval_trace?.channel_diagnostics ?? [];
  const answerable = detail?.retrieved_context?.answerability?.answerable;
  const inject = detail?.retrieved_context?.formatted_prompt ?? "";
  const profile = detail?.retrieved_context?.contract_profile;
  const contractKind = detail?.retrieved_context?.contract_kind;
  const twin = detail?.retrieved_context?.twin;
  const changeSet = detail?.retrieved_context?.change_set;
  const createCount = detail?.retrieved_context?.create_count;
  const architectSource = detail?.retrieved_context?.architect_source;
  const approxTok = inject ? Math.max(1, Math.round(inject.length / 4)) : 0;

  const copyInject = async () => {
    if (!inject) return;
    try {
      await navigator.clipboard.writeText(inject);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* ignore */
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/30 p-4 backdrop-blur-[1px]">
      <div className="flex h-full w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-xl">
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div>
            <p className="text-sm font-medium text-ink">Session detail</p>
            <p className="text-[11px] text-ink-muted">{projectName}</p>
          </div>
          <Button variant="ghost" size="sm" onClick={onClose}>
            <X className="h-4 w-4" />
          </Button>
        </div>
        <div className="flex gap-2 border-b border-line px-5 pt-3">
          <button
            type="button"
            onClick={() => setTab("evidence")}
            className={cn(
              "rounded-t-lg px-3 py-2 text-xs font-medium",
              tab === "evidence" ? "bg-surface-2 text-ink" : "text-ink-muted hover:text-ink",
            )}
          >
            Evidence
          </button>
          <button
            type="button"
            onClick={() => setTab("inject")}
            className={cn(
              "rounded-t-lg px-3 py-2 text-xs font-medium",
              tab === "inject" ? "bg-surface-2 text-ink" : "text-ink-muted hover:text-ink",
            )}
          >
            Injected prompt
          </button>
        </div>
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {loading || !detail ? (
            <div className="skeleton h-40 rounded-xl" />
          ) : tab === "inject" ? (
            <>
              <p className="rounded-lg border border-line bg-surface-2 px-3 py-2 text-[11px] leading-relaxed text-ink-soft">
                Tip: Prefer “Implement …” plus the seam to extend. Example: Implement risk scoring
                &amp; adaptive policies… Prefer extending existing policy/consent/enforcement; add
                tests like neighboring policy tests.
              </p>
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
                {profile && <span className="badge-muted">{profile}</span>}
                {contractKind && <span className="badge-muted">{contractKind}</span>}
                {typeof createCount === "number" && (
                  <span className="badge-muted">create {createCount}</span>
                )}
                {architectSource && <span className="badge-muted">{architectSource}</span>}
                {twin?.kind && (
                  <span className="badge-muted">
                    twin {twin.kind}
                    {twin.label ? `:${twin.label}` : ""}
                  </span>
                )}
                {typeof changeSet?.count === "number" && (
                  <span className="badge-muted">change set {changeSet.count}</span>
                )}
                {inject && (
                  <span className="badge-muted">
                    {inject.length} chars · ~{approxTok} tok
                  </span>
                )}
                <Button variant="subtle" size="sm" onClick={() => void copyInject()} disabled={!inject}>
                  {copied ? "Copied" : "Copy"}
                </Button>
              </div>
              {inject ? (
                <pre className="max-h-[70vh] overflow-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 p-4 font-mono text-[11px] leading-relaxed text-ink">
                  {inject}
                </pre>
              ) : (
                <p className="text-sm text-ink-muted">
                  No injected prompt stored for this session. Re-run prism_context / get context after
                  upgrading the backend to capture the exact contract.
                </p>
              )}
            </>
          ) : (
            <>
              <div>
                <p className="text-[12px] font-medium text-ink-muted">Question</p>
                <p className="mt-1 text-sm text-ink">{detail.query_text}</p>
              </div>
              {detail.response_summary && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Answer</p>
                  <p className="mt-1 whitespace-pre-wrap text-sm text-ink-soft">
                    {detail.response_summary}
                  </p>
                </div>
              )}
              <div className="flex flex-wrap gap-2 text-[11px] text-ink-muted">
                <span className="badge-muted capitalize">{detail.provider}</span>
                {detail.retrieved_context?.query_class && (
                  <span className="badge-muted">{detail.retrieved_context.query_class}</span>
                )}
                {typeof confidence === "number" && (
                  <span className="badge-muted">confidence {confidence.toFixed(2)}</span>
                )}
                {answerable === false && (
                  <span className="badge-muted">insufficient evidence</span>
                )}
                {detail.retrieved_context?.retrieval_trace?.pack_hash && (
                  <span className="badge-muted">
                    pack {detail.retrieved_context.retrieval_trace.pack_hash}
                  </span>
                )}
              </div>
              {symbols.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Evidence pack</p>
                  <ul className="mt-2 space-y-2">
                    {symbols.slice(0, 12).map((s, i) => (
                      <li key={i} className="rounded-lg border border-line px-3 py-2 text-xs text-ink-soft">
                        <p className="font-medium text-ink">{s.qualified_name || s.file_path}</p>
                        <p className="text-ink-muted">
                          {s.file_path}
                          {s.lines ? `:${s.lines}` : ""}
                        </p>
                        {s.match_channels && s.match_channels.length > 0 && (
                          <p className="mt-1 text-[10px] text-ink-faint">
                            channels: {s.match_channels.join(", ")}
                          </p>
                        )}
                        {s.summary && <p className="mt-1 text-ink-faint">{s.summary}</p>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {definitions.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Definitions followed</p>
                  <ul className="mt-2 space-y-2">
                    {definitions.slice(0, 8).map((d, i) => (
                      <li key={i} className="rounded-lg border border-line px-3 py-2 text-xs text-ink-soft">
                        <p className="font-medium text-ink">{d.qualified_name || d.file_path}</p>
                        <p className="text-ink-muted">
                          {d.file_path}:{d.start_line}-{d.end_line}
                          {d.definition_reason ? ` · ${d.definition_reason}` : ""}
                        </p>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {uncovered.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Uncovered entities</p>
                  <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-ink-soft">
                    {uncovered.map((u, i) => (
                      <li key={i}>{u}</li>
                    ))}
                  </ul>
                </div>
              )}
              {diagnostics.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Channel diagnostics</p>
                  <ul className="mt-2 space-y-1 text-[11px] text-ink-muted">
                    {diagnostics.slice(0, 8).map((d, i) => (
                      <li key={i}>
                        {(d.name || d.path || "?").toString()}
                        {d.channels?.length ? ` · ${d.channels.join(",")}` : ""}
                        {typeof d.score === "number" ? ` · ${d.score.toFixed(3)}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {facts.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Extracted facts</p>
                  <ul className="mt-2 space-y-2">
                    {facts.map((f) => (
                      <li key={f.id} className="rounded-lg border border-line px-3 py-2 text-xs text-ink-soft">
                        {f.fact_text}
                        {f.file_path && (
                          <p className="mt-1 text-ink-muted">{f.file_path}</p>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {warnings.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Warnings</p>
                  <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-amber-700">
                    {warnings.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default function SessionsPage() {
  const accessToken = getStoredSession()?.accessToken ?? null;

  const [sessions, setSessions] = useState<GptSessionItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [q, setQ] = useState("");
  const [qInput, setQInput] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [projectFilter, setProjectFilter] = useState("");

  const [detail, setDetail] = useState<GptSessionDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailProjectName, setDetailProjectName] = useState("");

  const projectName = useCallback(
    (projectId: string) => projects.find((p) => p.id === projectId)?.name ?? "Unknown project",
    [projects],
  );

  const load = useCallback(async () => {
    if (!accessToken) {
      setLoading(false);
      setError("Sign in again to load sessions.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [sessionRes, projectList] = await Promise.all([
        listGptSessions(accessToken, {
          status: statusFilter || undefined,
          provider: providerFilter || undefined,
          project_id: projectFilter || undefined,
          q: q || undefined,
          limit: PAGE_SIZE,
          offset,
        }),
        projects.length ? Promise.resolve(projects) : listProjects(accessToken),
      ]);
      setSessions(sessionRes.items);
      setTotal(sessionRes.total);
      if (!projects.length) setProjects(projectList);
    } catch (err) {
      setError(formatApiError(err, "Failed to load sessions"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken, statusFilter, providerFilter, projectFilter, q, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  const openDetail = async (session: GptSessionItem) => {
    if (!accessToken) return;
    setDetailProjectName(projectName(session.project_id));
    setDetailLoading(true);
    setDetail(null);
    try {
      const full = await getGptSessionDetail(accessToken, session.id);
      setDetail(full);
    } catch (err) {
      setError(formatApiError(err, "Failed to load session detail"));
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  };

  const submitSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setOffset(0);
    setQ(qInput.trim());
  };

  const hasNextPage = offset + PAGE_SIZE < total;
  const hasPrevPage = offset > 0;

  return (
    <Container className="py-10">
      <PageHeader
        eyebrow="History"
        title="Sessions"
        description="Every question asked through ChatGPT/Claude/MCP, with evidence packs and extracted facts."
        action={
          <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            Refresh
          </Button>
        }
      />

      <form onSubmit={submitSearch} className="mt-6 flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
          <input
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
            placeholder="Search questions and answers…"
            className="h-9 w-full rounded-xl border border-line bg-surface pl-9 pr-3 text-sm text-ink placeholder:text-ink-muted focus:border-line-strong focus:outline-none"
          />
        </div>

        <select
          value={providerFilter}
          onChange={(e) => {
            setOffset(0);
            setProviderFilter(e.target.value);
          }}
          className="h-9 rounded-xl border border-line bg-surface px-3 text-sm text-ink-soft focus:outline-none"
        >
          <option value="">All providers</option>
          <option value="chatgpt">ChatGPT</option>
          <option value="claude">Claude</option>
          <option value="mcp">MCP</option>
        </select>

        <select
          value={statusFilter}
          onChange={(e) => {
            setOffset(0);
            setStatusFilter(e.target.value);
          }}
          className="h-9 rounded-xl border border-line bg-surface px-3 text-sm text-ink-soft focus:outline-none"
        >
          <option value="">All statuses</option>
          <option value="open">Open</option>
          <option value="completed">Completed</option>
        </select>

        <select
          value={projectFilter}
          onChange={(e) => {
            setOffset(0);
            setProjectFilter(e.target.value);
          }}
          className="h-9 rounded-xl border border-line bg-surface px-3 text-sm text-ink-soft focus:outline-none"
        >
          <option value="">All projects</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>

        <Button type="submit" variant="cyan" size="sm">
          Search
        </Button>
      </form>

      {error && (
        <div className="mt-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3">
          <p className="text-sm text-red-700">{error}</p>
        </div>
      )}

      {loading ? (
        <div className="mt-6 space-y-4">
          {[0, 1, 2].map((i) => (
            <div key={i} className="skeleton h-40 rounded-2xl" />
          ))}
        </div>
      ) : sessions.length === 0 ? (
        <div className="mt-10 text-center">
          <p className="text-sm text-ink-muted">No sessions found.</p>
        </div>
      ) : (
        <div className="mt-6 space-y-4">
          {sessions.map((session) => (
            <SessionCard
              key={session.id}
              session={session}
              projectName={projectName(session.project_id)}
              onOpen={() => void openDetail(session)}
            />
          ))}
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="mt-8 flex items-center justify-between">
          <p className="text-[12px] text-ink-muted">
            {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
          </p>
          <div className="flex gap-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              disabled={!hasPrevPage || loading}
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Previous
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setOffset(offset + PAGE_SIZE)}
              disabled={!hasNextPage || loading}
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}

      {(detail || detailLoading) && (
        <SessionDetailPanel
          detail={detail}
          projectName={detailProjectName}
          loading={detailLoading}
          onClose={() => {
            setDetail(null);
            setDetailLoading(false);
          }}
        />
      )}
    </Container>
  );
}
