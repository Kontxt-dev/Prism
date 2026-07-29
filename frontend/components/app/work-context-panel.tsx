"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Link2, RefreshCw, Ticket, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  confirmContextRelation,
  createProjectBinding,
  formatApiError,
  getContextSnapshot,
  listJiraProjects,
  listJiraSites,
  listProjectBindings,
  listWorkItems,
  rejectContextRelation,
  triggerBindingSync,
  type ContextSnapshot,
  type JiraProject,
  type JiraSite,
  type ProjectBinding,
  type WorkEntitySummary,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export function WorkContextPanel({
  accessToken,
  projectId,
}: {
  accessToken: string;
  projectId: string;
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
      setError(formatApiError(err, "Failed to load work context"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, projectId, loadWorkItemsPage]);

  useEffect(() => {
    void load();
  }, [load]);

  const loadJiraProjects = async (site: JiraSite) => {
    setSelectedSite(site);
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
    try {
      await createProjectBinding(accessToken, projectId, {
        provider: "jira",
        external_workspace_id: selectedSite.id,
        external_resource_id: selectedJiraProject.key,
        site_url: selectedSite.url ?? undefined,
        site_name: selectedSite.name ?? undefined,
      });
      await load();
    } catch (err) {
      setError(formatApiError(err, "Failed to link Jira project"));
    } finally {
      setBusy(false);
    }
  };

  const syncBinding = async (bindingId: string) => {
    setBusy(true);
    try {
      await triggerBindingSync(accessToken, projectId, bindingId);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Sync failed"));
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
      setError(formatApiError(err, "Failed to load context snapshot"));
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmRelation = async (relationId: string) => {
    setBusy(true);
    try {
      await confirmContextRelation(accessToken, projectId, relationId);
      await inspectTicket();
    } catch (err) {
      setError(formatApiError(err, "Failed to confirm relation"));
    } finally {
      setBusy(false);
    }
  };

  const handleRejectRelation = async (relationId: string) => {
    setBusy(true);
    try {
      await rejectContextRelation(accessToken, projectId, relationId);
      await inspectTicket();
    } catch (err) {
      setError(formatApiError(err, "Failed to reject relation"));
    } finally {
      setBusy(false);
    }
  };

  const workContext = snapshot?.work_context as Record<string, unknown> | undefined;
  const requirements = (workContext?.requirements as string[]) || [];
  const comments = (workContext?.comments as string[]) || [];
  const inferred = snapshot?.inferred_context || [];
  const pending = snapshot?.pending_relations || [];

  return (
    <section className="mt-10">
      <div className="mb-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-brand/20 bg-brand/5">
            <Ticket className="h-4 w-4 text-brand" />
          </div>
          <div>
            <h2 className="font-display text-lg font-semibold text-ink">Work context</h2>
            <p className="text-[12px] text-ink-muted">Jira issues linked to this codebase</p>
          </div>
        </div>
        <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
        </Button>
      </div>

      {error && (
        <div className="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </div>
      )}

      <div className="card-elevated space-y-6 p-6">
        <div>
          <p className="text-[12px] font-medium text-ink-muted">Linked sources</p>
          {bindings.length === 0 ? (
            <p className="mt-2 text-sm text-ink-soft">No Jira project linked yet.</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {bindings.map((b) => (
                <li
                  key={b.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line px-4 py-3"
                >
                  <div>
                    <p className="text-sm text-ink">
                      {b.provider.toUpperCase()} · {b.external_resource_id}
                    </p>
                    <p className="text-[11px] text-ink-muted">
                      {b.entity_count} items · {b.sync_status}
                      {b.last_synced_at ? ` · synced ${new Date(b.last_synced_at).toLocaleString()}` : ""}
                    </p>
                  </div>
                  <Button variant="ghost" size="sm" onClick={() => void syncBinding(b.id)} disabled={busy}>
                    Sync
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {sites.length > 0 && (
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <p className="mb-2 text-[12px] font-medium text-ink-muted">Atlassian site</p>
              <select
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-soft"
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
              <p className="mb-2 text-[12px] font-medium text-ink-muted">Jira project</p>
              <select
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-soft"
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
        )}

        {selectedJiraProject && (
          <Button variant="primary" size="sm" onClick={() => void linkJiraProject()} disabled={busy}>
            <Link2 className="h-3.5 w-3.5" />
            Link {selectedJiraProject.key}
          </Button>
        )}

        {workItems.length > 0 && (
          <div>
            <div className="flex items-center justify-between">
              <p className="text-[12px] font-medium text-ink-muted">
                Synced tickets ({workItemsTotal})
              </p>
              <p className="text-[11px] text-ink-muted">
                {workItemsTotal === 0
                  ? "0 of 0"
                  : `${workItemsOffset + 1}–${Math.min(
                      workItemsOffset + workItems.length,
                      workItemsTotal,
                    )} of ${workItemsTotal}`}
              </p>
            </div>
            <ul className="mt-3 max-h-64 space-y-1 overflow-y-auto">
              {workItems.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => void inspectTicket(item.external_id.replace("jira:", ""))}
                    className="w-full rounded-lg px-3 py-2 text-left text-sm text-ink-soft hover:bg-canvas"
                  >
                    <span className="text-ink-muted">{item.external_id.replace("jira:", "")}</span>
                    {item.entity_type === "epic" ? " (epic)" : ""}
                    {item.title ? ` — ${item.title}` : ""}
                  </button>
                </li>
              ))}
            </ul>
            <div className="mt-2 flex items-center justify-end gap-2">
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
          </div>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <Input
            value={workKey}
            onChange={(e) => setWorkKey(e.target.value)}
            placeholder="Ticket key e.g. PAY-142"
            className="font-mono"
          />
          <Input
            value={messageQuery}
            onChange={(e) => setMessageQuery(e.target.value)}
            placeholder="Or describe the task in natural language"
          />
        </div>
        <Button variant="primary" onClick={() => void inspectTicket()} disabled={busy}>
          Inspect context
        </Button>

        {snapshot && (
          <div className="space-y-4 rounded-xl border border-line bg-surface p-4 text-sm">
            <p className="text-[11px] text-ink-muted">
              Confidence {(snapshot.overall_confidence * 100).toFixed(0)}%
              {snapshot.context_incomplete ? " · incomplete context" : ""}
            </p>
            <p className="text-ink-soft">{String(workContext?.title ?? snapshot.work_key)}</p>

            {requirements.length > 0 && (
              <div>
                <p className="text-[12px] font-medium text-ink-muted">Requirements</p>
                <ul className="mt-1 space-y-1 text-ink-soft">
                  {requirements.map((req) => (
                    <li key={req}>• {req}</li>
                  ))}
                </ul>
              </div>
            )}

            {comments.length > 0 && (
              <div>
                <p className="text-[12px] font-medium text-ink-muted">Comments ({comments.length})</p>
                <ul className="mt-1 max-h-32 space-y-1 overflow-y-auto text-ink-muted">
                  {comments.slice(0, 5).map((c, i) => (
                    <li key={i} className="truncate">
                      {c}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {snapshot.gaps.length > 0 && (
              <ul className="space-y-1 text-amber-800">
                {snapshot.gaps.map((gap) => (
                  <li key={gap}>• {gap}</li>
                ))}
              </ul>
            )}

            {(snapshot.contradictions || []).length > 0 && (
              <ul className="space-y-1 text-red-700">
                {(snapshot.contradictions || []).map((c) => (
                  <li key={c}>⚠ {c}</li>
                ))}
              </ul>
            )}

            {inferred.length > 0 && (
              <div>
                <p className="text-[12px] font-medium text-ink-muted">Inferred context</p>
                <ul className="mt-1 space-y-1 text-ink-soft">
                  {inferred.slice(0, 6).map((claim, i) => (
                    <li key={i}>
                      • {String(claim.claim)}{" "}
                      <span className="text-ink-muted">
                        ({((claim.confidence as number) * 100).toFixed(0)}%)
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {snapshot.code_targets.length > 0 && (
              <ul className="space-y-2">
                {snapshot.code_targets.slice(0, 5).map((t, i) => (
                  <li key={i} className="text-[11px] text-brand">
                    {(t.qualified_name as string) || (t.file_path as string)} ·{" "}
                    {((t.confidence as number) * 100).toFixed(0)}%
                  </li>
                ))}
              </ul>
            )}

            {(snapshot.related_tests || []).length > 0 && (
              <div>
                <p className="text-[12px] font-medium text-ink-muted">Related tests</p>
                <ul className="mt-1 space-y-1 text-[11px] text-emerald-600">
                  {(snapshot.related_tests || []).slice(0, 4).map((t, i) => (
                    <li key={i}>{(t.qualified_name as string) || (t.file_path as string)}</li>
                  ))}
                </ul>
              </div>
            )}

            {pending.length > 0 && (
              <div>
                <p className="text-[12px] font-medium text-ink-muted">
                  Review suggested links ({pending.length})
                </p>
                <ul className="mt-2 space-y-2">
                  {pending.map((rel) => (
                    <li
                      key={rel.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2"
                    >
                      <span className="text-[11px] text-ink-soft">
                        {rel.to_target_id} · {(rel.confidence * 100).toFixed(0)}% ({rel.source})
                      </span>
                      <div className="flex gap-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => void handleConfirmRelation(rel.id)}
                          disabled={busy}
                        >
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => void handleRejectRelation(rel.id)}
                          disabled={busy}
                        >
                          <X className="h-3.5 w-3.5 text-red-600" />
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
