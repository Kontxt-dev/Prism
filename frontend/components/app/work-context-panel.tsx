"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Link2, RefreshCw, Ticket, X } from "lucide-react";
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
  const [snapshot, setSnapshot] = useState<ContextSnapshot | null>(null);
  const [workKey, setWorkKey] = useState("");
  const [messageQuery, setMessageQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [bindingData, siteData, items] = await Promise.all([
        listProjectBindings(accessToken, projectId),
        listJiraSites(accessToken).catch(() => []),
        listWorkItems(accessToken, projectId).catch(() => []),
      ]);
      setBindings(bindingData);
      setSites(siteData);
      setWorkItems(items);
    } catch (err) {
      setError(formatApiError(err, "Failed to load work context"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, projectId]);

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
          <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-blue-400/20 bg-blue-400/10">
            <Ticket className="h-4 w-4 text-blue-300" />
          </div>
          <div>
            <h2 className="font-display text-lg font-semibold text-white">Work context</h2>
            <p className="text-[12px] text-white/35">Jira issues linked to this codebase</p>
          </div>
        </div>
        <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
        </Button>
      </div>

      {error && (
        <div className="mb-4 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
          {error}
        </div>
      )}

      <div className="card-elevated space-y-6 p-6">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">Linked sources</p>
          {bindings.length === 0 ? (
            <p className="mt-2 text-sm text-white/40">No Jira project linked yet.</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {bindings.map((b) => (
                <li
                  key={b.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/[0.06] px-4 py-3"
                >
                  <div>
                    <p className="font-mono text-sm text-white/85">
                      {b.provider.toUpperCase()} · {b.external_resource_id}
                    </p>
                    <p className="font-mono text-[10px] text-white/30">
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
              <p className="mb-2 text-xs text-white/40">Atlassian site</p>
              <select
                className="w-full rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-white/80"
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
              <p className="mb-2 text-xs text-white/40">Jira project</p>
              <select
                className="w-full rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-white/80"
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
          <Button variant="cyan" size="sm" onClick={() => void linkJiraProject()} disabled={busy}>
            <Link2 className="h-3.5 w-3.5" />
            Link {selectedJiraProject.key}
          </Button>
        )}

        {workItems.length > 0 && (
          <div>
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">Synced tickets</p>
            <ul className="mt-3 max-h-48 space-y-1 overflow-y-auto">
              {workItems.slice(0, 20).map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => void inspectTicket(item.external_id.replace("jira:", ""))}
                    className="w-full rounded-lg px-3 py-2 text-left text-sm text-white/70 hover:bg-white/[0.04]"
                  >
                    <span className="font-mono text-white/50">{item.external_id.replace("jira:", "")}</span>
                    {item.title ? ` — ${item.title}` : ""}
                  </button>
                </li>
              ))}
            </ul>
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
        <Button variant="cyan" onClick={() => void inspectTicket()} disabled={busy}>
          Inspect context
        </Button>

        {snapshot && (
          <div className="space-y-4 rounded-xl border border-white/[0.06] bg-white/[0.02] p-4 text-sm">
            <p className="font-mono text-[10px] text-white/35">
              Confidence {(snapshot.overall_confidence * 100).toFixed(0)}%
              {snapshot.context_incomplete ? " · incomplete context" : ""}
            </p>
            <p className="text-white/80">{String(workContext?.title ?? snapshot.work_key)}</p>

            {requirements.length > 0 && (
              <div>
                <p className="font-mono text-[10px] uppercase text-white/30">Requirements</p>
                <ul className="mt-1 space-y-1 text-white/70">
                  {requirements.map((req) => (
                    <li key={req}>• {req}</li>
                  ))}
                </ul>
              </div>
            )}

            {comments.length > 0 && (
              <div>
                <p className="font-mono text-[10px] uppercase text-white/30">Comments ({comments.length})</p>
                <ul className="mt-1 max-h-32 space-y-1 overflow-y-auto text-white/60">
                  {comments.slice(0, 5).map((c, i) => (
                    <li key={i} className="truncate">
                      {c}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {snapshot.gaps.length > 0 && (
              <ul className="space-y-1 text-amber-200/80">
                {snapshot.gaps.map((gap) => (
                  <li key={gap}>• {gap}</li>
                ))}
              </ul>
            )}

            {(snapshot.contradictions || []).length > 0 && (
              <ul className="space-y-1 text-red-200/80">
                {(snapshot.contradictions || []).map((c) => (
                  <li key={c}>⚠ {c}</li>
                ))}
              </ul>
            )}

            {inferred.length > 0 && (
              <div>
                <p className="font-mono text-[10px] uppercase text-white/30">Inferred context</p>
                <ul className="mt-1 space-y-1 text-white/65">
                  {inferred.slice(0, 6).map((claim, i) => (
                    <li key={i}>
                      • {String(claim.claim)}{" "}
                      <span className="text-white/35">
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
                  <li key={i} className="font-mono text-[11px] text-cyan-200/80">
                    {(t.qualified_name as string) || (t.file_path as string)} ·{" "}
                    {((t.confidence as number) * 100).toFixed(0)}%
                  </li>
                ))}
              </ul>
            )}

            {(snapshot.related_tests || []).length > 0 && (
              <div>
                <p className="font-mono text-[10px] uppercase text-white/30">Related tests</p>
                <ul className="mt-1 space-y-1 font-mono text-[11px] text-emerald-200/70">
                  {(snapshot.related_tests || []).slice(0, 4).map((t, i) => (
                    <li key={i}>{(t.qualified_name as string) || (t.file_path as string)}</li>
                  ))}
                </ul>
              </div>
            )}

            {pending.length > 0 && (
              <div>
                <p className="font-mono text-[10px] uppercase text-white/30">
                  Review suggested links ({pending.length})
                </p>
                <ul className="mt-2 space-y-2">
                  {pending.map((rel) => (
                    <li
                      key={rel.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] px-3 py-2"
                    >
                      <span className="font-mono text-[11px] text-white/70">
                        {rel.to_target_id} · {(rel.confidence * 100).toFixed(0)}% ({rel.source})
                      </span>
                      <div className="flex gap-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => void handleConfirmRelation(rel.id)}
                          disabled={busy}
                        >
                          <Check className="h-3.5 w-3.5 text-emerald-300" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => void handleRejectRelation(rel.id)}
                          disabled={busy}
                        >
                          <X className="h-3.5 w-3.5 text-red-300" />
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
