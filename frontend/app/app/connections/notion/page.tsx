"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  disconnectNotion,
  formatApiError,
  listNotionPages,
  listNotionWorkspaces,
  type NotionPage,
  type NotionWorkspace,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

export default function NotionConnectionsPage() {
  const searchParams = useSearchParams();
  const justConnected = searchParams.get("connected") === "1";
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [workspaces, setWorkspaces] = useState<NotionWorkspace[]>([]);
  const [pages, setPages] = useState<NotionPage[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [ws, pg] = await Promise.all([
        listNotionWorkspaces(accessToken),
        listNotionPages(accessToken),
      ]);
      setWorkspaces(ws);
      setPages(pg);
    } catch (err) {
      setError(formatApiError(err, "Failed to load Notion workspace"));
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
      await disconnectNotion(accessToken);
      setWorkspaces([]);
      setPages([]);
    } catch (err) {
      setError(formatApiError(err, "Failed to disconnect Notion"));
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
        title="Notion"
        description="Pages the connected integration can see. Link this workspace to a project from the Projects page to start indexing."
      />

      {justConnected && (
        <div className="mb-6 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">
          Notion connected successfully. Link this workspace to a project from the Projects page.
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
          <p className="mt-1 text-xs text-ink-muted">{pages.length} pages visible to the integration</p>
        </div>
        <ul>
          {pages.map((page) => (
            <li key={page.id} className="border-b border-line px-5 py-4 last:border-0">
              <p className="text-sm text-ink">{page.title || "Untitled"}</p>
              {page.last_edited_time && (
                <p className="text-[11px] text-ink-muted">
                  Edited {new Date(page.last_edited_time).toLocaleString()}
                </p>
              )}
            </li>
          ))}
          {!loading && pages.length === 0 && (
            <li className="px-5 py-8 text-center text-sm text-ink-muted">
              No pages shared with this integration yet. Share pages with it from Notion.
            </li>
          )}
        </ul>
      </section>
    </Container>
  );
}
