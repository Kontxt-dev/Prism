"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  FolderGit2,
  RefreshCw,
  Ticket,
} from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  disconnectJira,
  formatApiError,
  listJiraProjects,
  listJiraSites,
  type JiraProject,
  type JiraSite,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

export default function JiraConnectionsPage() {
  const searchParams = useSearchParams();
  const justConnected = searchParams.get("connected") === "1";
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [sites, setSites] = useState<JiraSite[]>([]);
  const [projects, setProjects] = useState<JiraProject[]>([]);
  const [selectedSite, setSelectedSite] = useState<JiraSite | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadSites = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      setSites(await listJiraSites(accessToken));
    } catch (err) {
      setError(formatApiError(err, "Failed to load Jira sites"));
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void loadSites();
  }, [loadSites]);

  const loadProjects = async (site: JiraSite) => {
    if (!accessToken) return;
    setSelectedSite(site);
    setError(null);
    try {
      setProjects(await listJiraProjects(accessToken, site.id));
    } catch (err) {
      setError(formatApiError(err, "Failed to load Jira projects"));
    }
  };

  const disconnect = async () => {
    if (!accessToken) return;
    try {
      await disconnectJira(accessToken);
      setSites([]);
      setProjects([]);
      setSelectedSite(null);
    } catch (err) {
      setError(formatApiError(err, "Failed to disconnect Jira"));
    }
  };

  const connected = sites.length > 0;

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
        title="Jira"
        description="Connect Atlassian once. Link a board from a Prism project to ingest tickets for chat."
      />

      {/* Plain-English path */}
      <ol className="mb-8 grid gap-2 sm:grid-cols-3">
        {[
          {
            n: "1",
            title: "Connect account",
            blurb: "Authorize Atlassian on this page.",
            done: connected,
          },
          {
            n: "2",
            title: "Link a board",
            blurb: "Pick a Jira project under Projects → Jira board.",
            done: false,
          },
          {
            n: "3",
            title: "Sync tickets",
            blurb: "Press Sync so Prism can cite issues in chat.",
            done: false,
          },
        ].map((step) => (
          <li
            key={step.n}
            className={cn(
              "rounded-[10px] border px-4 py-3",
              step.done ? "border-emerald-500/25 bg-emerald-500/[0.05]" : "border-line bg-surface",
            )}
          >
            <div className="flex items-center gap-2">
              {step.done ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-300" />
              ) : (
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-elevated text-[11px] font-medium text-ink-muted">
                  {step.n}
                </span>
              )}
              <p className="text-[13px] font-medium text-ink">{step.title}</p>
            </div>
            <p className="mt-1.5 text-[12px] leading-relaxed text-ink-muted">{step.blurb}</p>
          </li>
        ))}
      </ol>

      {(justConnected || connected) && (
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-brand/20 bg-brand/5 px-4 py-4">
          <div className="flex items-start gap-3">
            <Ticket className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
            <div>
              <p className="text-[13px] font-medium text-ink">
                {justConnected ? "Jira is connected" : "Account connected"}
              </p>
              <p className="mt-0.5 text-[12px] text-ink-muted">
                Next: open a Prism project and use the Jira board section to link + sync tickets.
              </p>
            </div>
          </div>
          <Link
            href="/app/projects"
            className="inline-flex items-center gap-1.5 rounded-xl bg-brand px-3.5 py-2 text-[12px] font-medium text-white shadow-btn hover:bg-brand-hover"
          >
            <FolderGit2 className="h-3.5 w-3.5" />
            Go to projects
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      )}

      {error && (
        <div className="mb-6 rounded-[10px] border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
          {error}
        </div>
      )}

      <div className="mb-4 flex items-center gap-3">
        <Button variant="ghost" size="sm" onClick={() => void loadSites()} disabled={loading}>
          <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} />
          Refresh
        </Button>
        {connected && (
          <Button variant="ghost" size="sm" onClick={() => void disconnect()}>
            Disconnect
          </Button>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-[10px] border border-line bg-surface shadow-card">
          <div className="border-b border-line px-5 py-4">
            <h2 className="text-sm font-medium text-ink">Atlassian sites</h2>
            <p className="mt-1 text-xs text-ink-muted">Sites available after you connect Jira</p>
          </div>
          <ul>
            {sites.map((site) => (
              <li key={site.id}>
                <button
                  type="button"
                  onClick={() => void loadProjects(site)}
                  className={cn(
                    "flex w-full items-center justify-between px-5 py-4 text-left transition-colors hover:bg-elevated",
                    selectedSite?.id === site.id && "bg-elevated",
                  )}
                >
                  <div>
                    <p className="text-sm text-ink">{site.name}</p>
                    <p className="text-[11px] text-ink-muted">{site.url}</p>
                  </div>
                  <Check
                    className={cn(
                      "h-4 w-4",
                      selectedSite?.id === site.id ? "text-brand" : "text-transparent",
                    )}
                  />
                </button>
              </li>
            ))}
            {!loading && sites.length === 0 && (
              <li className="px-5 py-10 text-center text-sm text-ink-muted">
                No sites yet. Connect Jira from Connections, then refresh here.
              </li>
            )}
          </ul>
        </section>

        <section className="rounded-[10px] border border-line bg-surface shadow-card">
          <div className="border-b border-line px-5 py-4">
            <h2 className="text-sm font-medium text-ink">Boards in this site</h2>
            <p className="mt-1 text-xs text-ink-muted">
              Preview only — linking happens on the Projects page under Jira board.
            </p>
          </div>
          <ul>
            {projects.map((project) => (
              <li
                key={project.key}
                className="border-b border-line px-5 py-4 last:border-0"
              >
                <p className="text-sm text-ink">
                  <span className="font-medium text-brand">{project.key}</span>
                  {project.name ? ` — ${project.name}` : ""}
                </p>
              </li>
            ))}
            {selectedSite && projects.length === 0 && (
              <li className="px-5 py-10 text-center text-sm text-ink-muted">
                No projects in this site.
              </li>
            )}
            {!selectedSite && (
              <li className="px-5 py-10 text-center text-sm text-ink-muted">
                Select a site to preview boards.
              </li>
            )}
          </ul>
        </section>
      </div>
    </Container>
  );
}
