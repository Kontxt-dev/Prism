"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, Check, RefreshCw, Search } from "lucide-react";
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
import { cn } from "@/lib/utils";

function RepoRow({
  repo,
  onConnect,
  connecting,
}: {
  repo: GitHubRepo;
  onConnect: () => void;
  connecting: boolean;
}) {
  return (
    <li className="group flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.05] px-5 py-4 transition-colors hover:bg-white/[0.02] last:border-0">
      <div className="flex items-center gap-3 min-w-0">
        <GithubIcon
          className={cn(
            "mt-0.5 shrink-0 transition-colors",
            connecting ? "text-cyan-300" : "text-white/40 group-hover:text-white/65",
          )}
        />
        <div className="min-w-0">
          <p className="font-mono text-sm text-white/85 truncate">{repo.full_name}</p>
          <div className="mt-0.5 flex items-center gap-2">
            <span
              className={cn(
                "badge",
                repo.private ? "badge-muted" : "bg-violet-400/10 text-violet-300 ring-1 ring-violet-400/20",
              )}
            >
              {repo.private ? "Private" : "Public"}
            </span>
            <span className="font-mono text-[10px] text-white/25">
              default: {repo.default_branch}
            </span>
          </div>
        </div>
      </div>
      <Button
        variant="cyan"
        size="sm"
        onClick={onConnect}
        disabled={connecting}
        className="shrink-0"
      >
        {connecting ? (
          <>
            <div className="dot-indexing scale-75" />
            Connecting…
          </>
        ) : (
          <>
            <Check className="h-3.5 w-3.5" />
            Connect &amp; index
          </>
        )}
      </Button>
    </li>
  );
}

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
  const errorRef = useRef<HTMLDivElement | null>(null);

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
      requestAnimationFrame(() => {
        errorRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    }
  };

  const filtered = repos.filter((repo) => {
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return repo.full_name.toLowerCase().includes(q) || repo.name.toLowerCase().includes(q);
  });

  return (
    <Container className="py-10">
      {/* Back link */}
      <Link
        href="/app/connections"
        className="mb-8 inline-flex items-center gap-2 font-mono text-[10px] uppercase tracking-wider text-white/30 transition hover:text-white/60"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Connections
      </Link>

      <PageHeader
        eyebrow="GitHub"
        title="Choose a repository"
        description="Prism clones and indexes committed code on the server. Pair the agent later for hybrid local WIP."
        action={
          <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            Refresh
          </Button>
        }
      />

      {justConnected && (
        <div className="mt-6 flex items-center gap-3 rounded-xl border border-emerald-400/20 bg-emerald-400/[0.06] px-4 py-3">
          <div className="dot-online" />
          <p className="text-sm text-emerald-200/90">
            GitHub connected successfully — pick a repository to index.
          </p>
        </div>
      )}

      {error && (
        <div
          ref={errorRef}
          className="mt-6 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3"
          role="alert"
        >
          <p className="text-sm text-red-200/90">{error}</p>
        </div>
      )}

      {/* Filter */}
      <div className="mt-6 flex items-center gap-3 max-w-md">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-white/25" />
          <Input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter repositories…"
            className="pl-10"
          />
        </div>
      </div>

      {/* Repo list */}
      {loading ? (
        <div className="mt-6 space-y-2">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="skeleton h-16 rounded-xl" />
          ))}
        </div>
      ) : (
        <div className="mt-6 overflow-hidden rounded-2xl border border-white/[0.08]">
          <ul className="divide-y divide-white/[0.04]">
            {filtered.length > 0 ? (
              filtered.map((repo) => (
                <RepoRow
                  key={repo.id}
                  repo={repo}
                  onConnect={() => void connectRepo(repo)}
                  connecting={busyRepo === repo.full_name}
                />
              ))
            ) : (
              <li className="py-12 text-center">
                <p className="text-sm text-white/35">
                  {filter ? "No repositories match your filter." : "No repositories found."}
                </p>
              </li>
            )}
          </ul>
        </div>
      )}

      {!loading && repos.length > 0 && (
        <p className="mt-4 font-mono text-[10px] text-white/25">
          {filtered.length} of {repos.length} repositories
          {user ? ` · ${user.email}` : ""}
        </p>
      )}
    </Container>
  );
}
