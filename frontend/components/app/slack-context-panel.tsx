"use client";

import { useCallback, useEffect, useState } from "react";
import { Link2, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  createProjectBinding,
  formatApiError,
  listProjectBindings,
  listSlackChannels,
  listSlackWorkspaces,
  triggerBindingSync,
  type ProjectBinding,
  type SlackChannel,
  type SlackWorkspace,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export function SlackContextPanel({
  accessToken,
  projectId,
}: {
  accessToken: string;
  projectId: string;
}) {
  const [workspace, setWorkspace] = useState<SlackWorkspace | null>(null);
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [bindings, setBindings] = useState<ProjectBinding[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyChannelId, setBusyChannelId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [workspaces, allChannels, allBindings] = await Promise.all([
        listSlackWorkspaces(accessToken).catch(() => []),
        listSlackChannels(accessToken).catch(() => []),
        listProjectBindings(accessToken, projectId),
      ]);
      setWorkspace(workspaces[0] ?? null);
      setChannels(allChannels);
      setBindings(allBindings.filter((b) => b.provider === "slack"));
    } catch (err) {
      setError(formatApiError(err, "Failed to load Slack status"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const link = async (channel: SlackChannel) => {
    if (!workspace?.id || !channel.id) return;
    setBusyChannelId(channel.id);
    setError(null);
    try {
      await createProjectBinding(accessToken, projectId, {
        provider: "slack",
        external_workspace_id: workspace.id,
        external_resource_id: channel.id,
        site_name: channel.name ?? undefined,
      });
      await load();
    } catch (err) {
      setError(formatApiError(err, "Failed to link channel"));
    } finally {
      setBusyChannelId(null);
    }
  };

  const sync = async (binding: ProjectBinding, cold: boolean) => {
    setBusyChannelId(binding.external_resource_id);
    setError(null);
    try {
      await triggerBindingSync(accessToken, projectId, binding.id, cold);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Sync failed"));
    } finally {
      setBusyChannelId(null);
    }
  };

  if (!workspace) {
    return (
      <section className="mt-10">
        <div className="card-elevated p-6">
          <p className="text-[12px] font-medium text-ink-muted">Slack</p>
          <p className="mt-2 text-sm text-ink-soft">
            No Slack workspace connected yet. Connect one from{" "}
            <a href="/app/connections" className="text-brand">
              Connections
            </a>
            .
          </p>
        </div>
      </section>
    );
  }

  const bindingFor = (channelId: string | null | undefined) =>
    bindings.find((b) => b.external_resource_id === channelId);

  return (
    <section className="mt-10">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="font-display text-lg font-semibold text-ink">Slack</h2>
          <p className="text-[12px] text-ink-muted">
            {workspace.name} — linked channels' threads surface in GPT context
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

      <div className="card-elevated space-y-3 p-6">
        {channels.length === 0 && (
          <p className="text-sm text-ink-soft">
            No channels visible to the bot yet. Invite it to channels from Slack.
          </p>
        )}
        {channels.map((channel) => {
          const binding = bindingFor(channel.id);
          const busy = busyChannelId === channel.id;
          return (
            <div
              key={channel.id}
              className="flex items-center justify-between gap-3 rounded-xl border border-line px-4 py-3"
            >
              <div className="min-w-0">
                <p className="truncate text-sm text-ink">#{channel.name}</p>
                {binding ? (
                  <p className="text-[11px] text-ink-muted">
                    {binding.entity_count} threads indexed · {binding.sync_status}
                    {binding.last_synced_at
                      ? ` · synced ${new Date(binding.last_synced_at).toLocaleString()}`
                      : ""}
                  </p>
                ) : (
                  <p className="text-[11px] text-ink-muted">Not linked</p>
                )}
                {binding?.last_error && (
                  <p className="text-[11px] text-red-700">{binding.last_error}</p>
                )}
              </div>
              {binding ? (
                <div className="flex shrink-0 gap-2">
                  <Button variant="ghost" size="sm" onClick={() => void sync(binding, false)} disabled={busy}>
                    Sync
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => void sync(binding, true)} disabled={busy}>
                    Full resync
                  </Button>
                </div>
              ) : (
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => void link(channel)}
                  disabled={busy || !channel.is_member}
                  className="shrink-0"
                >
                  <Link2 className="h-3.5 w-3.5" />
                  Link
                </Button>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
