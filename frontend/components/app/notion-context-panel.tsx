"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Link2, Loader2, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  createProjectBinding,
  formatApiError,
  listNotionDatabases,
  listNotionWorkspaces,
  listProjectBindings,
  triggerBindingSync,
  type NotionDatabase,
  type NotionWorkspace,
  type ProjectBinding,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { StatusPill, syncLabel, syncProgressText } from "./sync-status";

export function NotionContextPanel({
  accessToken,
  projectId,
}: {
  accessToken: string;
  projectId: string;
}) {
  const [workspace, setWorkspace] = useState<NotionWorkspace | null>(null);
  const [databases, setDatabases] = useState<NotionDatabase[]>([]);
  const [selectedDbIds, setSelectedDbIds] = useState<string[]>([]);
  const [binding, setBinding] = useState<ProjectBinding | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [workspaces, bindings, dbs] = await Promise.all([
        listNotionWorkspaces(accessToken).catch(() => []),
        listProjectBindings(accessToken, projectId),
        listNotionDatabases(accessToken).catch(() => []),
      ]);
      setWorkspace(workspaces[0] ?? null);
      const notionBinding = bindings.find((b) => b.provider === "notion") ?? null;
      setBinding(notionBinding);
      setDatabases(dbs);
      const meta = (notionBinding?.external_meta_json || {}) as {
        notion_work_databases?: string[];
      };
      if (meta.notion_work_databases?.length) {
        setSelectedDbIds(meta.notion_work_databases);
      }
    } catch (err) {
      setError(formatApiError(err, "Failed to load Notion status"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  // Soft poll while syncing so page counts and stage update live.
  useEffect(() => {
    if (!binding) return;
    const s = (binding.sync_status || "").toLowerCase();
    if (!["syncing", "running", "pending", "queued"].includes(s)) return;
    const id = setInterval(() => {
      void load();
    }, 4000);
    return () => clearInterval(id);
  }, [binding, load]);

  const toggleDb = (id: string) => {
    setSelectedDbIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  };

  const link = async () => {
    if (!workspace?.id) return;
    setBusy(true);
    setError(null);
    try {
      await createProjectBinding(accessToken, projectId, {
        provider: "notion",
        external_workspace_id: workspace.id,
        external_resource_id: workspace.id,
        site_name: workspace.name ?? undefined,
        notion_work_databases: selectedDbIds,
        external_meta: {
          notion_work_databases: selectedDbIds,
        },
      });
      await load();
    } catch (err) {
      setError(formatApiError(err, "Failed to link Notion workspace"));
    } finally {
      setBusy(false);
    }
  };

  const sync = async (cold: boolean) => {
    if (!binding) return;
    setBusy(true);
    setError(null);
    try {
      await triggerBindingSync(accessToken, projectId, binding.id, cold);
      // Optimistically flip to "syncing" so the poller above kicks in right away.
      setBinding((prev) => (prev ? { ...prev, sync_status: "syncing", last_error: null } : prev));
      setTimeout(() => {
        void load();
      }, 1000);
    } catch (err) {
      setError(formatApiError(err, "Sync failed"));
    } finally {
      setBusy(false);
    }
  };

  if (!workspace) {
    return (
      <section className="mt-10">
        <div className="card-elevated p-6">
          <p className="text-[12px] font-medium text-ink-muted">Notion</p>
          <p className="mt-2 text-sm text-ink-soft">
            No Notion workspace connected yet. Connect one from{" "}
            <a href="/app/connections" className="text-brand">
              Connections
            </a>
            .
          </p>
        </div>
      </section>
    );
  }

  const status = syncLabel(binding?.sync_status);
  const progressText = binding ? syncProgressText(binding, "pages") : null;

  return (
    <section className="mt-10">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="font-display text-lg font-semibold text-ink">Notion</h2>
          <p className="text-[12px] text-ink-muted">
            {binding
              ? workspace.name
              : `${workspace.name} — select work databases to treat as tickets`}
          </p>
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

      <div className="card-elevated space-y-4 p-6">
        {!binding ? (
          <>
            {databases.length > 0 && (
              <div className="space-y-2">
                <p className="text-[12px] font-medium text-ink-muted">
                  Work databases (optional — pages in these DBs sync as work items)
                </p>
                <ul className="max-h-40 space-y-1 overflow-auto">
                  {databases.map((db) => (
                    <li key={db.id}>
                      <label className="flex cursor-pointer items-center gap-2 text-[13px] text-ink-soft">
                        <input
                          type="checkbox"
                          checked={selectedDbIds.includes(db.id)}
                          onChange={() => toggleDb(db.id)}
                        />
                        <span>{db.title || db.id}</span>
                      </label>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <Button variant="primary" size="sm" onClick={() => void link()} disabled={busy}>
              <Link2 className="h-3.5 w-3.5" />
              Link {workspace.name}
            </Button>
          </>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-display text-[20px] font-semibold tabular-nums text-ink">
                {binding.entity_count.toLocaleString()} pages indexed
              </p>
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
            </div>
            <p className="text-[12px] text-ink-muted">
              {progressText ??
                (binding.last_synced_at
                  ? `Synced ${new Date(binding.last_synced_at).toLocaleString()}`
                  : status.help)}
            </p>
            {selectedDbIds.length > 0 && (
              <p className="text-[12px] text-ink-muted">
                Work databases: {selectedDbIds.length} selected
              </p>
            )}
            {binding.last_error && (
              <p className="text-[12px] text-red-700">{binding.last_error}</p>
            )}
            <div className="flex gap-2">
              <Button variant="ghost" size="sm" onClick={() => void sync(false)} disabled={busy}>
                Sync
              </Button>
              <Button variant="ghost" size="sm" onClick={() => void sync(true)} disabled={busy}>
                Full resync
              </Button>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
