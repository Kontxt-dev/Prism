"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  FolderGit2,
  Monitor,
  Plug,
  Sparkles,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { Container } from "@/components/ui/container";
import { listAgentDevices, listProjects, type AgentDeviceDetail, type Project } from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

function MiniStat({
  label,
  value,
  hint,
}: {
  label: string;
  value: string | number;
  hint?: string;
}) {
  return (
    <div className="metric-card min-h-[108px]">
      <p className="text-[12px] font-medium text-ink-muted">{label}</p>
      <p className="mt-3 font-display text-[28px] font-semibold tracking-[-0.04em] text-ink tabular-nums">
        {value}
      </p>
      {hint && <p className="mt-1 text-[11px] text-ink-faint">{hint}</p>}
    </div>
  );
}

export default function DashboardPage() {
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!accessToken) return;
    try {
      const [p, d] = await Promise.all([listProjects(accessToken), listAgentDevices(accessToken)]);
      setProjects(p);
      setDevices(d);
    } catch {
      /* silent */
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!accessToken) return;
    const id = setInterval(() => {
      void listAgentDevices(accessToken)
        .then(setDevices)
        .catch(() => undefined);
    }, 8000);
    return () => clearInterval(id);
  }, [accessToken]);

  const firstName = user?.full_name?.split(" ")[0] ?? null;
  const onlineDevices = devices.filter((d) => d.is_online);
  const offlineDevices = devices.filter((d) => !d.is_online);
  const agentOnline = onlineDevices.length > 0;
  const fullyIndexed = projects.filter((p) => p.index_status === "ready_semantic").length;
  const totalFiles = projects.reduce((s, p) => s + p.file_count, 0);
  const totalSymbols = projects.reduce((s, p) => s + p.symbol_count, 0);

  return (
    <Container className="py-8 sm:py-10">
      <section className="relative mb-6 overflow-hidden rounded-2xl border border-line bg-surface p-6 shadow-card sm:p-8">
        <div className="relative flex flex-wrap items-end justify-between gap-6">
          <div>
            <p className="eyebrow">Your workspace</p>
            <h1 className="mt-3 font-display text-display-xl text-ink">
              {firstName ? (
                <>
                  Hey {firstName}, <span className="text-gradient">ready to ship?</span>
                </>
              ) : (
                <span className="text-gradient">Ready to ship?</span>
              )}
            </h1>
            <p className="mt-3 max-w-lg text-[15px] leading-relaxed text-ink-muted">
              Agent status, indexed repos, and next actions — focused and clear.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link
              href="/app/connections"
              className="inline-flex items-center gap-2 rounded-xl border border-line bg-surface px-4 py-2.5 text-[13px] font-medium text-ink shadow-card transition hover:bg-elevated"
            >
              <Plug className="h-4 w-4 text-brand" strokeWidth={1.75} />
              Connections
            </Link>
            <Link
              href="/app/projects"
              className="inline-flex items-center gap-2 rounded-xl bg-brand px-4 py-2.5 text-[13px] font-medium text-white shadow-btn transition hover:bg-brand-hover"
            >
              <Sparkles className="h-4 w-4" strokeWidth={1.75} />
              Projects
            </Link>
          </div>
        </div>
      </section>

      {/* Agent status — primary signal */}
      <section
        className={cn(
          "relative mb-4 overflow-hidden rounded-2xl border p-5 shadow-card sm:p-6",
          agentOnline
            ? "border-emerald-500/25 bg-emerald-500/[0.06]"
            : devices.length > 0
              ? "border-amber-500/25 bg-amber-500/[0.06]"
              : "border-line bg-surface",
        )}
      >
        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <div
              className={cn(
                "flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl shadow-soft",
                agentOnline
                  ? "bg-grad-mint text-emerald-800 dark:text-emerald-200"
                  : devices.length
                    ? "bg-grad-warm text-amber-900 dark:text-amber-200"
                    : "bg-grad-sky text-brand",
              )}
            >
              {agentOnline ? (
                <Wifi className="h-6 w-6" strokeWidth={1.75} />
              ) : (
                <WifiOff className="h-6 w-6" strokeWidth={1.75} />
              )}
            </div>
            <div>
              <p className="text-[12px] font-medium text-ink-muted">Desktop Agent</p>
              <h2 className="mt-1 font-display text-[22px] font-semibold tracking-[-0.03em] text-ink">
                {loading
                  ? "Checking…"
                  : agentOnline
                    ? "System online"
                    : devices.length > 0
                      ? "System offline"
                      : "Not connected"}
              </h2>
              <p className="mt-1.5 max-w-xl text-[13.5px] leading-relaxed text-ink-soft">
                {loading
                  ? "Loading agent status…"
                  : agentOnline
                    ? `${onlineDevices.length} computer${onlineDevices.length === 1 ? "" : "s"} ready for local indexing.`
                    : devices.length > 0
                      ? "Open Kontxt Agent on your computer to come back online."
                      : "Pair Kontxt Agent from Connections to index local repositories."}
              </p>
            </div>
          </div>
          <Link
            href="/app/connections"
            className="inline-flex items-center gap-1.5 rounded-xl bg-brand px-4 py-2.5 text-[13px] font-medium text-white shadow-btn hover:bg-brand-hover"
          >
            {devices.length ? "Manage agent" : "Connect agent"}
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        {!loading && devices.length > 0 && (
          <div className="relative mt-5 grid gap-2 sm:grid-cols-2">
            {devices.slice(0, 4).map((device) => (
              <div
                key={device.id}
                className="flex items-center gap-3 rounded-2xl border border-line bg-surface px-3.5 py-3 shadow-card"
              >
                <Monitor className="h-4 w-4 shrink-0 text-ink-faint" strokeWidth={1.75} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] font-medium text-ink">
                    {device.hostname || device.name}
                  </p>
                  <p className="mt-0.5 flex items-center gap-1.5 text-[11px] text-ink-faint">
                    {device.is_online ? (
                      <>
                        <span className="dot-online scale-75" /> Online
                      </>
                    ) : (
                      <>
                        <span className="dot-offline" /> Offline
                      </>
                    )}
                  </p>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <div className="grid gap-4 lg:grid-cols-12">
        {loading ? (
          <>
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="skeleton h-[108px] lg:col-span-3" />
            ))}
          </>
        ) : (
          <>
            <div className="lg:col-span-3">
              <MiniStat
                label="Online now"
                value={onlineDevices.length}
                hint={
                  offlineDevices.length
                    ? `${offlineDevices.length} offline`
                    : devices.length
                      ? "all online"
                      : "pair an agent"
                }
              />
            </div>
            <div className="lg:col-span-3">
              <MiniStat
                label="Repositories"
                value={projects.length}
                hint={fullyIndexed > 0 ? `${fullyIndexed} fully indexed` : undefined}
              />
            </div>
            <div className="lg:col-span-3">
              <MiniStat label="Files indexed" value={totalFiles.toLocaleString()} />
            </div>
            <div className="lg:col-span-3">
              <MiniStat label="Symbols" value={totalSymbols.toLocaleString()} />
            </div>
          </>
        )}

        <Link
          href="/app/projects"
          className="feature-card-navy group relative block min-h-[160px] lg:col-span-7"
        >
          <div className="bento-blob bg-sky-300/40" />
          <div className="relative flex h-full flex-col">
            <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-2xl bg-white/15 text-white">
              <FolderGit2 className="h-5 w-5" strokeWidth={1.75} />
            </div>
            <p className="font-display text-[18px] font-semibold tracking-[-0.03em] text-white">
              Index &amp; explore code
            </p>
            <p className="mt-1.5 max-w-md text-[13px] leading-relaxed text-white/75">
              Browse local or GitHub repositories, run symbol search, and open graph insights.
            </p>
            <span className="mt-auto inline-flex items-center gap-1.5 pt-6 text-[13px] font-medium text-white/90">
              Open Projects
              <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
            </span>
          </div>
        </Link>

        <Link
          href="/app/connections"
          className="feature-card-sky group relative block min-h-[160px] lg:col-span-5"
        >
          <div className="bento-blob bg-surface" />
          <div className="relative flex h-full flex-col">
            <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-2xl bg-surface text-brand">
              <Plug className="h-5 w-5" strokeWidth={1.75} />
            </div>
            <p className="font-display text-[18px] font-semibold tracking-[-0.03em]">Connections</p>
            <p className="mt-1.5 text-[13px] leading-relaxed opacity-75">
              Agent, GitHub, Jira, ChatGPT &amp; Claude — connect or disconnect only.
            </p>
            <span className="mt-auto inline-flex items-center gap-1.5 pt-6 text-[13px] font-medium">
              Manage
              <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
            </span>
          </div>
        </Link>

        <div className="surface-panel relative p-6 lg:col-span-8">
          <div className="relative mb-5 flex items-center justify-between gap-3">
            <div>
              <h2 className="font-display text-display-sm text-ink">Recent projects</h2>
              <p className="mt-1 text-[13px] text-ink-muted">Latest indexed repositories</p>
            </div>
            <Link
              href="/app/projects"
              className="inline-flex items-center gap-1.5 rounded-xl bg-surface px-3 py-2 text-[12px] font-medium text-brand shadow-card transition hover:bg-surface"
            >
              View all
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          {loading ? (
            <div className="space-y-3">
              {[0, 1, 2].map((i) => (
                <div key={i} className="skeleton h-16 rounded-2xl" />
              ))}
            </div>
          ) : projects.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-line-strong bg-surface/50 px-5 py-10 text-center">
              <Zap className="mx-auto h-6 w-6 text-brand" />
              <p className="mt-3 font-display text-[15px] font-semibold text-ink">No projects yet</p>
              <p className="mt-1 text-[13px] text-ink-muted">
                Connect an agent or GitHub, then index your first repository.
              </p>
              <div className="mt-5 flex flex-wrap justify-center gap-2">
                <Link
                  href="/app/connections"
                  className="inline-flex items-center gap-2 rounded-xl border border-line bg-surface px-4 py-2.5 text-[13px] font-medium text-ink shadow-card"
                >
                  Connections
                </Link>
                <Link
                  href="/app/projects"
                  className="inline-flex items-center gap-2 rounded-xl bg-brand px-4 py-2.5 text-[13px] font-medium text-white shadow-btn"
                >
                  Go to Projects
                  <ArrowRight className="h-4 w-4" />
                </Link>
              </div>
            </div>
          ) : (
            <div className="space-y-2.5">
              {projects.slice(0, 4).map((project) => (
                <Link
                  key={project.id}
                  href="/app/projects"
                  className="group flex items-center justify-between gap-4 rounded-2xl border border-line bg-surface/90 px-4 py-3.5 shadow-card transition-all hover:-translate-y-0.5 hover:bg-surface hover:shadow-card-hover"
                >
                  <div className="flex items-center gap-3.5">
                    <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-grad-sky text-brand shadow-soft">
                      <FolderGit2 className="h-4 w-4" strokeWidth={1.75} />
                    </div>
                    <div>
                      <p className="text-[14px] font-medium tracking-[-0.015em] text-ink">
                        {project.name}
                      </p>
                      <p className="mt-0.5 font-mono text-[11px] text-ink-faint">
                        {project.file_count.toLocaleString()} files ·{" "}
                        {project.symbol_count.toLocaleString()} symbols
                      </p>
                    </div>
                  </div>
                  {project.index_status === "ready_semantic" ? (
                    <span className="badge-emerald">
                      <CheckCircle2 className="mr-1 h-3 w-3" />
                      Indexed
                    </span>
                  ) : project.index_status.startsWith("indexing") ? (
                    <span className="badge-amber">Indexing</span>
                  ) : (
                    <span className="badge-muted">{project.index_status}</span>
                  )}
                </Link>
              ))}
            </div>
          )}
        </div>

        <div className="surface-panel relative flex min-h-[220px] flex-col justify-between p-6 lg:col-span-4">
          <div className="bento-blob bg-amber-200/50" />
          <div className="relative">
            <p className="text-[12px] font-medium text-ink-muted">Sessions</p>
            <p className="mt-2 font-display text-[18px] font-semibold tracking-[-0.02em] text-ink">
              AI conversations
            </p>
            <p className="mt-1.5 text-[13px] text-ink-muted">
              Review ChatGPT &amp; Claude sessions synced into Kontxt.dev.
            </p>
          </div>
          <Link
            href="/app/sessions"
            className="relative mt-4 inline-flex items-center gap-1.5 text-[13px] font-medium text-brand"
          >
            Open sessions
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>
    </Container>
  );
}
