"use client";

import { useCallback, useEffect, useState } from "react";
import { Link2, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  createProjectBinding,
  formatApiError,
  listNotionWorkspaces,
  listProjectBindings,
  triggerBindingSync,
  type NotionWorkspace,
  type ProjectBinding,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export function NotionContextPanel({
  accessToken,
  projectId,
}: {
  accessToken: string;
  projectId: string;
}) {
  const [workspace, setWorkspace] = useState<NotionWorkspace | null>(null);
  const [binding, setBinding] = useState<ProjectBinding | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [workspaces, bindings] = await Promise.all([
        listNotionWorkspaces(accessToken).catch(() => []),
        listProjectBindings(accessToken, projectId),
      ]);
      setWorkspace(workspaces[0] ?? null);
      setBinding(bindings.find((b) => b.provider === "notion") ?? null);
    } catch (err) {
      setError(formatApiError(err, "Failed to load Notion status"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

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
      await load();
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

  return (
    <section className="mt-10">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="font-display text-lg font-semibold text-ink">Notion</h2>
          <p className="text-[12px] text-ink-muted">{workspace.name} — indexed pages surface in GPT context</p>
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
          <Button variant="primary" size="sm" onClick={() => void link()} disabled={busy}>
            <Link2 className="h-3.5 w-3.5" />
            Link {workspace.name}
          </Button>
        ) : (
          <>
            <p className="text-sm text-ink">
              {binding.entity_count} pages indexed · {binding.sync_status}
              {binding.last_synced_at
                ? ` · synced ${new Date(binding.last_synced_at).toLocaleString()}`
                : ""}
            </p>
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
