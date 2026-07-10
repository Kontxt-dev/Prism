"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { GithubIcon } from "@/components/ui/github-icon";
import { Input } from "@/components/ui/input";
import {
  connectGitHubProject,
  formatApiError,
  listGitHubRepos,
  type GitHubRepo,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";

export default function GitHubConnectionsPage() {
  const searchParams = useSearchParams();
  const justConnected = searchParams.get("connected") === "1";
  const accessToken = getStoredSession()?.accessToken ?? null;
  const { user } = useAuth();
  const [repos, setRepos] = useState<GitHubRepo[]>([]);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyRepo, setBusyRepo] = useState<string | null>(null);
  const [connectedMsg, setConnectedMsg] = useState(justConnected);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      setRepos(await listGitHubRepos(accessToken));
    } catch (err) {
      setError(formatApiError(err, "Failed to load repositories"));
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
  }, [load]);

  const connectRepo = async (repo: GitHubRepo) => {
    if (!accessToken) return;
    setBusyRepo(repo.full_name);
    setError(null);
    try {
      await connectGitHubProject(accessToken, {
        repo_full_name: repo.full_name,
        branch: repo.default_branch,
        name: repo.name,
      });
      window.location.href = "/app/projects";
    } catch (err) {
      setError(formatApiError(err, "Failed to connect repository"));
      setBusyRepo(null);
    }
  };

  const filtered = repos.filter((repo) => {
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return repo.full_name.toLowerCase().includes(q) || repo.name.toLowerCase().includes(q);
  });

  return (
    <Container className="py-10">
      <div className="mb-6">
        <Link
          href="/app/connections"
          className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-wider text-white/40 hover:text-white/70"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Connections
        </Link>
      </div>

      <PageHeader
        eyebrow="GitHub"
        title="Choose a repository"
        description="Prism clones and indexes committed code on the server. Pair the agent later for hybrid local WIP."
        action={
          <Button onClick={() => void load()} disabled={loading} className="gap-2">
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        }
      />

      {connectedMsg && (
        <p className="mt-6 rounded-xl border border-emerald-500/20 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
          GitHub connected successfully. Pick a repository to index.
        </p>
      )}

      {error && (
        <p className="mt-6 rounded-xl border border-red-500/20 bg-red-500/10 px-4 py-3 text-sm text-red-200">
          {error}
        </p>
      )}

      <div className="mt-6">
        <Input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter repositories…"
          className="max-w-md"
        />
      </div>

      {loading ? (
        <p className="mt-10 font-mono text-xs text-white/35">Loading repositories…</p>
      ) : (
        <ul className="mt-6 divide-y divide-white/[0.06] rounded-2xl border border-white/[0.08]">
          {filtered.map((repo) => (
            <li
              key={repo.id}
              className="flex flex-wrap items-center justify-between gap-4 px-5 py-4 hover:bg-white/[0.02]"
            >
              <div className="flex items-start gap-3">
                <GithubIcon className="mt-0.5 text-white/50" />
                <div>
                  <p className="font-mono text-sm text-white">{repo.full_name}</p>
                  <p className="mt-0.5 font-mono text-[10px] text-white/35">
                    {repo.private ? "Private" : "Public"} · default {repo.default_branch}
                  </p>
                </div>
              </div>
              <Button
                onClick={() => void connectRepo(repo)}
                disabled={busyRepo === repo.full_name}
              >
                {busyRepo === repo.full_name ? "Connecting…" : "Connect & index"}
              </Button>
            </li>
          ))}
          {filtered.length === 0 && (
            <li className="px-5 py-8 text-center text-sm text-white/40">No repositories match.</li>
          )}
        </ul>
      )}

      {user && (
        <p className="mt-8 font-mono text-[10px] text-white/30">Account: {user.email}</p>
      )}
    </Container>
  );
}
