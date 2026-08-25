"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  disconnectSlack,
  formatApiError,
  listSlackChannels,
  listSlackWorkspaces,
  type SlackChannel,
  type SlackWorkspace,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

export default function SlackConnectionsPage() {
  const searchParams = useSearchParams();
  const justConnected = searchParams.get("connected") === "1";
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [workspaces, setWorkspaces] = useState<SlackWorkspace[]>([]);
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [ws, ch] = await Promise.all([
        listSlackWorkspaces(accessToken),
        listSlackChannels(accessToken),
      ]);
      setWorkspaces(ws);
      setChannels(ch);
    } catch (err) {
      setError(formatApiError(err, "Failed to load Slack workspace"));
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
  }, [load]);

  const disconnect = async () => {
    if (!accessToken) return;
    try {
      await disconnectSlack(accessToken);
      setWorkspaces([]);
      setChannels([]);
    } catch (err) {
      setError(formatApiError(err, "Failed to disconnect Slack"));
    }
  };

  return (
    <Container className="py-8">
      <Link
        href="/app/connections"
        className="mb-6 inline-flex items-center gap-2 text-sm text-ink-muted hover:text-ink-soft"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to connections
      </Link>

      <PageHeader
        title="Slack"
        description="Channels the bot can see. Link a channel to a project from the Projects page to start indexing its threads."
      />

      {justConnected && (
        <div className="mb-6 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">
          Slack connected successfully. Link a channel to a project from the Projects page.
        </div>
      )}

      {error && (
        <div className="mb-6 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </div>
      )}

      <div className="mb-4 flex items-center gap-3">
        <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} />
          Refresh
        </Button>
        <Button variant="ghost" size="sm" onClick={() => void disconnect()}>
          Disconnect
        </Button>
      </div>

      <section className="rounded-xl border border-line bg-surface">
        <div className="border-b border-line px-5 py-4">
          <h2 className="text-sm font-medium text-ink-soft">
            {workspaces[0]?.name ?? "Workspace"}
          </h2>
          <p className="mt-1 text-xs text-ink-muted">
            {channels.length} channels visible to the bot
          </p>
        </div>
        <ul>
          {channels.map((channel) => (
            <li
              key={channel.id}
              className="flex items-center justify-between border-b border-line px-5 py-4 last:border-0"
            >
              <p className="text-sm text-ink">#{channel.name}</p>
              <div className="flex gap-2">
                {channel.is_private && <span className="badge-muted">Private</span>}
                {!channel.is_member && <span className="badge-amber">Bot not added</span>}
              </div>
            </li>
          ))}
          {!loading && channels.length === 0 && (
            <li className="px-5 py-8 text-center text-sm text-ink-muted">
              No channels visible to the bot yet. Invite it to channels from Slack.
            </li>
          )}
        </ul>
      </section>
    </Container>
  );
}
