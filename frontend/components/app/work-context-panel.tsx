"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Link2,
  Loader2,
  RefreshCw,
  Ticket,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  createProjectBinding,
  formatApiError,
  getContextSnapshot,
  listJiraProjects,
  listJiraSites,
  listProjectBindings,
  listWorkItems,
  triggerBindingSync,
  type ContextSnapshot,
  type JiraProject,
  type JiraSite,
  type ProjectBinding,
  type WorkEntitySummary,
} from "@/lib/api";
import { cn } from "@/lib/utils";

function formatPrismContextBlock(
  header: string,
  targets: Record<string, unknown>[],
): string {
  const lines = targets.map((t) => {
    const name = (t.qualified_name as string) || (t.file_path as string) || "unknown";
    const filePath = (t.file_path as string) || "";
    const start = t.start_line;
    const end = t.end_line;
    const range = start != null && end != null ? `${filePath}:${start}-${end}` : filePath;
    return `- ${name} (${range})`;
  });
  return `[Prism context — ${header}]\n${lines.join("\n")}\n[/Prism context]`;
}

function syncLabel(status: string | null | undefined): {
  label: string;
  tone: "ok" | "warn" | "bad" | "idle";
  help: string;
} {
  const s = (status || "").toLowerCase();
  if (s === "ready" || s === "synced" || s === "idle" || s === "completed") {
    return {
      label: "Up to date",
      tone: "ok",
      help: "Prism has this Jira board synced and ready for chat.",
    };
  }
  if (s === "syncing" || s === "running" || s === "pending" || s === "queued") {
    return {
      label: "Syncing…",
      tone: "warn",
      help: "Tickets are being pulled in. This can take a minute for large boards.",
    };
  }
  if (s === "failed" || s === "error") {
    return {
      label: "Needs attention",
      tone: "bad",
      help: "Last sync failed. Try Sync again, or Full re-sync if tickets look incomplete.",
    };
  }
  return {
    label: status || "Not synced yet",
    tone: "idle",
    help: "Link a board, then press Sync to pull tickets into Prism.",
  };
}

function StatusPill({
  tone,
  children,
}: {
  tone: "ok" | "warn" | "bad" | "idle";
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium",
        tone === "ok" && "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
        tone === "warn" && "bg-amber-500/12 text-amber-800 dark:text-amber-200",
        tone === "bad" && "bg-red-500/12 text-red-700 dark:text-red-300",
        tone === "idle" && "bg-elevated text-ink-muted",
      )}
    >
      {children}
    </span>
  );
}

export function WorkContextPanel({
  accessToken,
  projectId,
  projectName,
}: {
  accessToken: string;
  projectId: string;
  projectName?: string;
}) {
  const [bindings, setBindings] = useState<ProjectBinding[]>([]);
  const [sites, setSites] = useState<JiraSite[]>([]);
  const [jiraProjects, setJiraProjects] = useState<JiraProject[]>([]);
  const [selectedSite, setSelectedSite] = useState<JiraSite | null>(null);
  const [selectedJiraProject, setSelectedJiraProject] = useState<JiraProject | null>(null);
  const [workItems, setWorkItems] = useState<WorkEntitySummary[]>([]);
  const [workItemsTotal, setWorkItemsTotal] = useState(0);
  const [workItemsOffset, setWorkItemsOffset] = useState(0);
  const WORK_ITEMS_PAGE_SIZE = 20;
  const [snapshot, setSnapshot] = useState<ContextSnapshot | null>(null);
  const [workKey, setWorkKey] = useState("");
  const [messageQuery, setMessageQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [syncNote, setSyncNote] = useState<string | null>(null);

  const jiraBindings = useMemo(
    () => bindings.filter((b) => b.provider === "jira"),
    [bindings],
  );
  const primary = jiraBindings[0] ?? null;
  const status = syncLabel(primary?.sync_status);

  const loadWorkItemsPage = useCallback(
    async (offset: number) => {
      try {
        const page = await listWorkItems(accessToken, projectId, {
          limit: WORK_ITEMS_PAGE_SIZE,
          offset,
        });
        setWorkItems(page.items);
        setWorkItemsTotal(page.total);
        setWorkItemsOffset(page.offset);
      } catch {
        setWorkItems([]);
        setWorkItemsTotal(0);
      }
    },
    [accessToken, projectId],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [bindingData, siteData] = await Promise.all([
        listProjectBindings(accessToken, projectId),
        listJiraSites(accessToken).catch(() => []),
      ]);
      setBindings(bindingData);
      setSites(siteData);
      await loadWorkItemsPage(0);
    } catch (err) {
      setError(formatApiError(err, "Failed to load Jira status"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, projectId, loadWorkItemsPage]);

  useEffect(() => {
    void load();
  }, [load]);

  // Soft poll while syncing so the UI feels alive.
  useEffect(() => {
    if (!primary) return;
    const s = (primary.sync_status || "").toLowerCase();
    if (!["syncing", "running", "pending", "queued"].includes(s)) return;
    const id = setInterval(() => {
      void load();
    }, 4000);
    return () => clearInterval(id);
  }, [primary, load]);

  const loadJiraProjects = async (site: JiraSite) => {
    setSelectedSite(site);
    setSelectedJiraProject(null);
    try {
      setJiraProjects(await listJiraProjects(accessToken, site.id));
    } catch (err) {
      setError(formatApiError(err, "Failed to load Jira projects"));
    }
  };

  const linkJiraProject = async () => {
    if (!selectedSite || !selectedJiraProject) return;
    setBusy(true);
    setError(null);
    setSyncNote(null);
    try {
      await createProjectBinding(accessToken, projectId, {
        provider: "jira",
        external_workspace_id: selectedSite.id,
        external_resource_id: selectedJiraProject.key,
        site_url: selectedSite.url ?? undefined,
        site_name: selectedSite.name ?? undefined,
      });
      setSyncNote(
        `Linked ${selectedJiraProject.key}. Prism is starting the first sync — tickets will appear below.`,
      );
      await load();
    } catch (err) {
      setError(formatApiError(err, "Failed to link Jira project"));
    } finally {
      setBusy(false);
    }
  };

  const syncBinding = async (bindingId: string, cold: boolean) => {
    setBusy(true);
    setError(null);
    setSyncNote(
      cold
        ? "Full re-sync started — Prism will re-read the whole board. Keep this page open."
        : "Quick sync started — pulling latest ticket changes.",
    );
    try {
      await triggerBindingSync(accessToken, projectId, bindingId, cold);
      
      // Optimistically update the status so that the soft-polling useEffect triggers
      setBindings((prev) =>
        prev.map((b) =>
          b.id === bindingId ? { ...b, sync_status: "syncing", last_error: null } : b
        )
      );
      
      // Delay the first load slightly to give the background worker a chance to pick up the job
      setTimeout(() => {
        void load();
      }, 1000);
    } catch (err) {
      setError(formatApiError(err, "Sync failed"));
      setSyncNote(null);
    } finally {
      setBusy(false);
    }
  };

  const inspectTicket = async (key?: string) => {
    setBusy(true);
    setError(null);
    try {
      const snap = await getContextSnapshot(accessToken, projectId, {
        work_key: key || workKey || undefined,
        message: messageQuery || undefined,
      });
      setSnapshot(snap);
      if (!workKey && snap.work_key) setWorkKey(snap.work_key);
    } catch (err) {
      setError(formatApiError(err, "Failed to load ticket context"));
    } finally {
      setBusy(false);
    }
  };

  const workContext = snapshot?.work_context as Record<string, unknown> | undefined;
  const requirements = (workContext?.requirements as string[]) || [];
  const comments = (workContext?.comments as string[]) || [];
  const hasBoard = Boolean(primary);
  const ticketsReady = workItemsTotal > 0;

  return (
    <section className="mt-10">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-[10px] border border-brand/20 bg-brand/5">
            <Ticket className="h-4 w-4 text-brand" />
          </div>
          <div>
            <h2 className="font-display text-lg font-semibold text-ink">Jira board</h2>
            <p className="text-[12px] text-ink-muted">
              See whether Prism has your tickets, then sync or re-sync anytime
            </p>
          </div>
        </div>
        <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading || busy}>
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
        </Button>
      </div>

      {error && (
        <div className="mb-4 rounded-[10px] border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
          {error}
        </div>
      )}
      {syncNote && !error && (
        <div className="mb-4 rounded-[10px] border border-brand/20 bg-brand/5 px-4 py-3 text-sm text-ink-soft">
          {syncNote}
        </div>
      )}

      {/* Hero status card */}
      <div className="card-elevated mb-4 overflow-hidden p-0">
        <div
          className={cn(
            "border-b border-line px-5 py-4 sm:px-6",
            status.tone === "ok" && "bg-emerald-500/[0.05]",
            status.tone === "warn" && "bg-amber-500/[0.06]",
            status.tone === "bad" && "bg-red-500/[0.05]",
          )}
        >
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <p className="text-[12px] font-medium text-ink-muted">Board status</p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <p className="font-display text-[20px] font-semibold tracking-[-0.03em] text-ink">
                  {!hasBoard
                    ? "No Jira board linked"
                    : ticketsReady
                      ? `${primary!.external_resource_id} is in Prism`
                      : `${primary!.external_resource_id} linked`}
                </p>
                {hasBoard && (
                  <StatusPill tone={status.tone}>
                    {status.tone === "warn" ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : status.tone === "ok" ? (
                      <CheckCircle2 className="h-3 w-3" />
                    ) : status.tone === "bad" ? (
                      <AlertTriangle className="h-3 w-3" />
                    ) : null}
                    {status.label}
                  </StatusPill>
                )}
              </div>
              <p className="mt-2 max-w-xl text-[13px] leading-relaxed text-ink-soft">
                {!hasBoard
                  ? "Connect Jira under Connections, then pick a site and project below to give Prism ticket context."
                  : status.help}
              </p>
            </div>
            {hasBoard && (
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="primary"
                  size="sm"
                  disabled={busy}
                  onClick={() => void syncBinding(primary!.id, false)}
                >
                  {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                  Sync latest
                </Button>
                <Button
                  variant="default"
                  size="sm"
                  disabled={busy}
                  onClick={() => void syncBinding(primary!.id, true)}
                >
                  Full re-sync
                </Button>
              </div>
            )}
          </div>
        </div>

        <div className="grid gap-0 sm:grid-cols-3">
          <div className="border-b border-line px-5 py-4 sm:border-b-0 sm:border-r sm:px-6">
            <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
              Tickets in Prism
            </p>
            <p className="mt-2 font-display text-[26px] font-semibold tabular-nums text-ink">
              {loading ? "—" : workItemsTotal.toLocaleString()}
            </p>
            <p className="mt-1 text-[12px] text-ink-muted">
              {ticketsReady ? "Available in chat & enhance" : "Nothing synced yet"}
            </p>
          </div>
          <div className="border-b border-line px-5 py-4 sm:border-b-0 sm:border-r sm:px-6">
            <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
              Last sync
            </p>
            <p className="mt-2 font-display text-[16px] font-semibold text-ink">
              {primary?.last_synced_at
                ? new Date(primary.last_synced_at).toLocaleString()
                : "Never"}
            </p>
            <p className="mt-1 text-[12px] text-ink-muted">
              Use Full re-sync if tickets look incomplete
            </p>
          </div>
          <div className="px-5 py-4 sm:px-6">
            <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
              Context quality
            </p>
            <p className="mt-2 font-display text-[16px] font-semibold text-ink">
              {!hasBoard
                ? "Not connected"
                : ticketsReady
                  ? "Ready for grounded answers"
                  : primary?.sync_status === "syncing"
                    ? "Syncing right now…"
                    : "Waiting for first sync"}
            </p>
            <p className="mt-1 text-[12px] text-ink-muted">
              {primary?.sync_status === "syncing"
                ? "Fetching issues and comments"
                : primary?.last_error
                  ? `Last error: ${primary.last_error.slice(0, 80)}`
                  : "Descriptions, status, and links feed chat"}
            </p>
          </div>
        </div>
      </div>

      {/* Link flow — only when no board or adding another */}
      {sites.length === 0 ? (
        <div className="rounded-[10px] border border-dashed border-line-strong bg-surface/60 px-5 py-8 text-center">
          <p className="font-display text-[15px] font-semibold text-ink">Connect Jira first</p>
          <p className="mx-auto mt-2 max-w-md text-[13px] text-ink-muted">
            Authorize your Atlassian account in Connections, then come back here to pick which
            board Prism should ingest.
          </p>
          <a
            href="/app/connections/jira"
            className="mt-4 inline-flex items-center gap-2 rounded-xl bg-brand px-4 py-2.5 text-[13px] font-medium text-white shadow-btn"
          >
            Open Jira connection
          </a>
        </div>
      ) : (
        <div className="card-elevated space-y-4 p-5 sm:p-6">
          <div>
            <p className="text-[13px] font-medium text-ink">
              {hasBoard ? "Link another board (optional)" : "Step 1 — Choose your board"}
            </p>
            <p className="mt-1 text-[12px] text-ink-muted">
              Pick the Atlassian site, then the Jira project key Prism should keep in sync.
            </p>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <p className="mb-2 text-[12px] font-medium text-ink-muted">Atlassian site</p>
              <select
                className="w-full rounded-xl border border-line bg-surface px-3 py-2.5 text-sm text-ink-soft"
                value={selectedSite?.id ?? ""}
                onChange={(e) => {
                  const site = sites.find((s) => s.id === e.target.value);
                  if (site) void loadJiraProjects(site);
                }}
              >
                <option value="">Select site…</option>
                {sites.map((site) => (
                  <option key={site.id} value={site.id}>
                    {site.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <p className="mb-2 text-[12px] font-medium text-ink-muted">Jira project / board</p>
              <select
                className="w-full rounded-xl border border-line bg-surface px-3 py-2.5 text-sm text-ink-soft"
                value={selectedJiraProject?.key ?? ""}
                onChange={(e) => {
                  const proj = jiraProjects.find((p) => p.key === e.target.value);
                  setSelectedJiraProject(proj ?? null);
                }}
                disabled={!selectedSite}
              >
                <option value="">Select project…</option>
                {jiraProjects.map((p) => (
                  <option key={p.key} value={p.key}>
                    {p.key} — {p.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {selectedJiraProject && (
            <Button variant="primary" size="sm" onClick={() => void linkJiraProject()} disabled={busy}>
              <Link2 className="h-3.5 w-3.5" />
              Link {selectedJiraProject.key} and start ingest
            </Button>
          )}
        </div>
      )}

      {/* Ticket browser */}
      {hasBoard && (
        <div className="card-elevated mt-4 space-y-4 p-5 sm:p-6">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-[13px] font-medium text-ink">Synced tickets</p>
              <p className="mt-1 text-[12px] text-ink-muted">
                Click a ticket to preview what Prism will use as context
              </p>
            </div>
            <p className="text-[11px] text-ink-muted">
              {workItemsTotal === 0
                ? "0 tickets"
                : `${workItemsOffset + 1}–${Math.min(
                    workItemsOffset + workItems.length,
                    workItemsTotal,
                  )} of ${workItemsTotal}`}
            </p>
          </div>

          {workItems.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line px-4 py-8 text-center text-[13px] text-ink-muted">
              No tickets yet. Press <span className="font-medium text-ink">Sync latest</span> above.
            </div>
          ) : (
            <>
              <ul className="max-h-64 space-y-1 overflow-y-auto">
                {workItems.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => void inspectTicket(item.external_id.replace("jira:", ""))}
                      className="flex w-full items-start gap-3 rounded-xl px-3 py-2.5 text-left transition hover:bg-elevated"
                    >
                      <span className="mt-0.5 shrink-0 font-mono text-[11px] text-brand">
                        {item.external_id.replace("jira:", "")}
                      </span>
                      <span className="min-w-0 flex-1 text-[13px] text-ink-soft">
                        {item.title || "Untitled"}
                        {item.entity_type === "epic" ? (
                          <span className="ml-2 text-[11px] text-ink-faint">epic</span>
                        ) : null}
                      </span>
                      {item.status && (
                        <span className="shrink-0 text-[11px] text-ink-faint">{item.status}</span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
              <div className="flex items-center justify-end gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={workItemsOffset === 0}
                  onClick={() =>
                    void loadWorkItemsPage(Math.max(0, workItemsOffset - WORK_ITEMS_PAGE_SIZE))
                  }
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  Prev
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={workItemsOffset + workItems.length >= workItemsTotal}
                  onClick={() => void loadWorkItemsPage(workItemsOffset + WORK_ITEMS_PAGE_SIZE)}
                >
                  Next
                  <ChevronRight className="h-3.5 w-3.5" />
                </Button>
              </div>
            </>
          )}

          <div className="border-t border-line pt-4">
            <p className="mb-2 text-[12px] font-medium text-ink-muted">Look up a specific ticket</p>
            <div className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]">
              <Input
                value={workKey}
                onChange={(e) => setWorkKey(e.target.value)}
                placeholder="Ticket key e.g. KAN-115"
                className="font-mono"
              />
              <Input
                value={messageQuery}
                onChange={(e) => setMessageQuery(e.target.value)}
                placeholder="Or describe the task…"
              />
              <Button variant="primary" onClick={() => void inspectTicket()} disabled={busy}>
                Preview context
              </Button>
            </div>
          </div>

          {snapshot && (
            <div className="space-y-4 rounded-[10px] border border-line bg-elevated/40 p-4 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <StatusPill tone={snapshot.context_incomplete ? "warn" : "ok"}>
                  {snapshot.context_incomplete ? "Partial context" : "Context looks complete"}
                </StatusPill>
                <span className="text-[11px] text-ink-muted">
                  Confidence {(snapshot.overall_confidence * 100).toFixed(0)}%
                </span>
              </div>
              <p className="font-medium text-ink">
                {String(workContext?.title ?? snapshot.work_key)}
              </p>

              {requirements.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">Requirements Prism sees</p>
                  <ul className="mt-1 space-y-1 text-ink-soft">
                    {requirements.map((req) => (
                      <li key={req}>• {req}</li>
                    ))}
                  </ul>
                </div>
              )}

              {comments.length > 0 && (
                <div>
                  <p className="text-[12px] font-medium text-ink-muted">
                    Comments ({comments.length})
                  </p>
                  <ul className="mt-1 max-h-32 space-y-1 overflow-y-auto text-ink-muted">
                    {comments.slice(0, 5).map((c, i) => (
                      <li key={i} className="truncate">
                        {c}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {snapshot.code_targets.length > 0 && (
                <pre className="whitespace-pre-wrap rounded-xl bg-canvas p-3 font-mono text-[11px] text-ink-soft">
                  {formatPrismContextBlock(
                    projectName ?? snapshot.work_key,
                    snapshot.code_targets.slice(0, 10),
                  )}
                </pre>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
