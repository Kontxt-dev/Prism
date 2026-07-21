"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, Check, RefreshCw } from "lucide-react";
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

  return (
    <Container className="py-8">
      <Link
        href="/app/connections"
        className="mb-6 inline-flex items-center gap-2 text-sm text-white/45 hover:text-white/70"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to connections
      </Link>

      <PageHeader
        title="Jira"
        description="Connect your Atlassian site. Link Jira projects to Prism projects for deep work context."
      />

      {justConnected && (
        <div className="mb-6 rounded-lg border border-emerald-400/20 bg-emerald-400/5 px-4 py-3 text-sm text-emerald-300">
          Jira connected successfully. Select a site below, then link projects from the Projects page.
        </div>
      )}

      {error && (
        <div className="mb-6 rounded-lg border border-red-400/20 bg-red-400/5 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}

      <div className="mb-4 flex items-center gap-3">
        <Button variant="ghost" size="sm" onClick={() => void loadSites()} disabled={loading}>
          <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} />
          Refresh
        </Button>
        <Button variant="ghost" size="sm" onClick={() => void disconnect()}>
          Disconnect
        </Button>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-white/[0.06] bg-white/[0.02]">
          <div className="border-b border-white/[0.06] px-5 py-4">
            <h2 className="text-sm font-medium text-white/80">Atlassian sites</h2>
          </div>
          <ul>
            {sites.map((site) => (
              <li key={site.id}>
                <button
                  type="button"
                  onClick={() => void loadProjects(site)}
                  className={cn(
                    "flex w-full items-center justify-between px-5 py-4 text-left transition-colors hover:bg-white/[0.03]",
                    selectedSite?.id === site.id && "bg-white/[0.04]",
                  )}
                >
                  <div>
                    <p className="text-sm text-white/85">{site.name}</p>
                    <p className="font-mono text-[10px] text-white/30">{site.url}</p>
                  </div>
                  <Check
                    className={cn(
                      "h-4 w-4",
                      selectedSite?.id === site.id ? "text-cyan-300" : "text-transparent",
                    )}
                  />
                </button>
              </li>
            ))}
            {!loading && sites.length === 0 && (
              <li className="px-5 py-8 text-center text-sm text-white/35">
                No sites found. Connect Jira from the Connections page first.
              </li>
            )}
          </ul>
        </section>

        <section className="rounded-xl border border-white/[0.06] bg-white/[0.02]">
          <div className="border-b border-white/[0.06] px-5 py-4">
            <h2 className="text-sm font-medium text-white/80">Jira projects</h2>
            <p className="mt-1 text-xs text-white/35">
              Link these to a Prism project from the Projects page.
            </p>
          </div>
          <ul>
            {projects.map((project) => (
              <li
                key={project.key}
                className="border-b border-white/[0.05] px-5 py-4 last:border-0"
              >
                <p className="font-mono text-sm text-white/85">
                  {project.key}
                  {project.name ? ` — ${project.name}` : ""}
                </p>
              </li>
            ))}
            {selectedSite && projects.length === 0 && (
              <li className="px-5 py-8 text-center text-sm text-white/35">No projects in this site.</li>
            )}
            {!selectedSite && (
              <li className="px-5 py-8 text-center text-sm text-white/35">Select a site to view projects.</li>
            )}
          </ul>
        </section>
      </div>
    </Container>
  );
}
