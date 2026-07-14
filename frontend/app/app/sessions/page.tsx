"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, MessageSquare, RefreshCw, Search, Sparkles } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  formatApiError,
  listGptSessions,
  listProjects,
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
    return <Sparkles className="h-3.5 w-3.5 text-emerald-300" />;
  }
  return <MessageSquare className="h-3.5 w-3.5 text-emerald-300" />;
}

function SessionCard({ session, projectName }: { session: GptSessionItem; projectName: string }) {
  const meta = STATUS_META[session.status] ?? { label: session.status, className: "badge-muted" };
  return (
    <div className="card-elevated space-y-3 rounded-2xl p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.1] bg-white/[0.04]">
            <ProviderIcon provider={session.provider} />
          </div>
          <div>
            <p className="text-[11px] font-medium capitalize text-white/70">{session.provider}</p>
            <p className="font-mono text-[10px] text-white/35">{projectName}</p>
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
        <p className="text-[11px] uppercase tracking-wide text-white/30">Question</p>
        <p className="mt-1 text-sm leading-relaxed text-white/85">{session.query_text}</p>
      </div>

      {session.response_summary ? (
        <div className="border-t border-white/[0.06] pt-3">
          <p className="text-[11px] uppercase tracking-wide text-white/30">Answer</p>
          <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-white/60">
            {session.response_summary}
          </p>
        </div>
      ) : (
        <div className="border-t border-white/[0.06] pt-3">
          <p className="text-xs text-white/25">No answer synced back yet.</p>
        </div>
      )}

      <p className="font-mono text-[10px] text-white/25">
        {new Date(session.created_at).toLocaleString()}
        {session.completed_at ? ` → completed ${new Date(session.completed_at).toLocaleString()}` : ""}
      </p>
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
        description="Every question asked through the ChatGPT/Claude extensions, and what came back."
        action={
          <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            Refresh
          </Button>
        }
      />

      <form onSubmit={submitSearch} className="mt-6 flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-white/30" />
          <input
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
            placeholder="Search questions and answers…"
            className="h-9 w-full rounded-xl border border-white/[0.1] bg-white/[0.04] pl-9 pr-3 text-sm text-white placeholder:text-white/30 focus:border-white/20 focus:outline-none"
          />
        </div>

        <select
          value={providerFilter}
          onChange={(e) => {
            setOffset(0);
            setProviderFilter(e.target.value);
          }}
          className="h-9 rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 text-sm text-white/80 focus:outline-none"
        >
          <option value="">All providers</option>
          <option value="chatgpt">ChatGPT</option>
          <option value="claude">Claude</option>
        </select>

        <select
          value={statusFilter}
          onChange={(e) => {
            setOffset(0);
            setStatusFilter(e.target.value);
          }}
          className="h-9 rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 text-sm text-white/80 focus:outline-none"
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
          className="h-9 rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 text-sm text-white/80 focus:outline-none"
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
        <div className="mt-6 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3">
          <p className="text-sm text-red-200/90">{error}</p>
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
          <p className="text-sm text-white/40">No sessions found.</p>
        </div>
      ) : (
        <div className="mt-6 space-y-4">
          {sessions.map((session) => (
            <SessionCard
              key={session.id}
              session={session}
              projectName={projectName(session.project_id)}
            />
          ))}
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="mt-8 flex items-center justify-between">
          <p className="font-mono text-[11px] text-white/30">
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
    </Container>
  );
}
