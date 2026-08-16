"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Circle,
  FolderGit2,
  Loader2,
  MessageCircle,
  Plug,
  RefreshCw,
  Ticket,
  Wifi,
  WifiOff,
} from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  formatApiError,
  getOpsHealth,
  listAgentDevices,
  listConnectors,
  listProjectBindings,
  listProjects,
  retryOpsDlq,
  triggerBindingSync,
  type AgentDeviceDetail,
  type ConnectorStatus,
  type OpsHealth,
  type Project,
  type ProjectBinding,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

type SetupStep = {
  id: string;
  title: string;
  blurb: string;
  done: boolean;
  href: string;
  cta: string;
};

function StepDot({ done, active }: { done: boolean; active?: boolean }) {
  if (done) {
    return (
      <span className="flex h-7 w-7 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-300">
        <CheckCircle2 className="h-4 w-4" />
      </span>
    );
  }
  return (
    <span
      className={cn(
        "flex h-7 w-7 items-center justify-center rounded-full border",
        active ? "border-brand bg-brand/10 text-brand" : "border-line text-ink-faint",
      )}
    >
      <Circle className="h-3 w-3" />
    </span>
  );
}

export default function DashboardPage() {
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [connectors, setConnectors] = useState<ConnectorStatus[]>([]);
  const [bindings, setBindings] = useState<ProjectBinding[]>([]);
  const [ops, setOps] = useState<OpsHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setError(null);
    try {
      const [p, d, c, health] = await Promise.all([
        listProjects(accessToken),
        listAgentDevices(accessToken),
        listConnectors(accessToken).catch(() => [] as ConnectorStatus[]),
        getOpsHealth(accessToken).catch(() => null),
      ]);
      setProjects(p);
      setDevices(d);
      setConnectors(c);
      setOps(health);

      if (p[0]) {
        const b = await listProjectBindings(accessToken, p[0].id).catch(() => []);
        setBindings(b);
      } else {
        setBindings([]);
      }
    } catch (err) {
      setError(formatApiError(err, "Failed to load dashboard"));
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (window.location.hash !== "#system-health") return;
    const t = window.setTimeout(() => {
      document.getElementById("system-health")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 200);
    return () => window.clearTimeout(t);
  }, [loading]);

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
  const agentOnline = onlineDevices.length > 0;
  const github = connectors.find((c) => c.provider === "github");
  const jira = connectors.find((c) => c.provider === "jira");
  const jiraBinding = bindings.find((b) => b.provider === "jira") ?? null;
  const primaryProject = projects[0] ?? null;
  const fullyIndexed = projects.filter((p) => p.index_status === "ready_semantic").length;
  const codeReady = fullyIndexed > 0 || projects.some((p) => p.file_count > 0);
  const jiraTickets = jiraBinding?.entity_count ?? 0;
  const jiraSyncing = ["syncing", "running", "pending", "queued"].includes(
    (jiraBinding?.sync_status || "").toLowerCase(),
  );
  const jiraFailed = (jiraBinding?.sync_status || "").toLowerCase() === "failed";

  const steps: SetupStep[] = useMemo(
    () => [
      {
        id: "agent",
        title: "Pair your coding agent",
        blurb: "So Prism can index local folders and stay in sync while you work.",
        done: devices.length > 0,
        href: "/app/connections",
        cta: devices.length ? "Manage agent" : "Pair agent",
      },
      {
        id: "code",
        title: "Index a repository",
        blurb: "GitHub or local — this is what chat and enhance search against.",
        done: codeReady,
        href: "/app/projects",
        cta: codeReady ? "View projects" : "Add a repo",
      },
      {
        id: "jira",
        title: "Optional: connect Jira",
        blurb: "Link a board so answers can cite tickets, requirements, and status.",
        done: Boolean(jira?.connected && jiraBinding && jiraTickets > 0),
        href: jira?.connected ? "/app/projects" : "/app/connections/jira",
        cta: jiraBinding ? "Manage board" : jira?.connected ? "Link a board" : "Connect Jira",
      },
    ],
    [devices.length, codeReady, jira, jiraBinding, jiraTickets],
  );

  const nextStep = steps.find((s) => !s.done) ?? null;
  const setupDone = steps.every((s) => s.done || s.id === "jira");

  const resyncJira = async (cold: boolean) => {
    if (!accessToken || !primaryProject || !jiraBinding) return;
    setBusy(true);
    setNote(cold ? "Full Jira re-sync started…" : "Syncing latest Jira changes…");
    try {
      await triggerBindingSync(accessToken, primaryProject.id, jiraBinding.id, cold);
      await load();
      setNote(cold ? "Full re-sync queued." : "Sync queued.");
    } catch (err) {
      setError(formatApiError(err, "Jira sync failed"));
      setNote(null);
    } finally {
      setBusy(false);
    }
  };

  const retryFailedJobs = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      const res = await retryOpsDlq(accessToken);
      setNote(
        res.retried > 0
          ? `Retried ${res.retried} failed sync job${res.retried === 1 ? "" : "s"}.`
          : "Nothing waiting in the retry queue.",
      );
      await load();
    } catch (err) {
      setError(formatApiError(err, "Could not retry failed jobs"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Container className="py-8 sm:py-10">
      {/* Hero — one composition */}
      <section className="relative mb-8 overflow-hidden rounded-[28px] border border-line bg-surface shadow-card">
        <div
          className="pointer-events-none absolute inset-0 opacity-90"
          style={{ background: "var(--bg-glow)" }}
        />
        <div className="relative px-6 py-8 sm:px-10 sm:py-10">
          <p className="text-[12px] font-medium uppercase tracking-[0.14em] text-ink-muted">
            Prism
          </p>
          <h1 className="mt-3 max-w-2xl font-display text-[clamp(2rem,4vw,2.75rem)] font-semibold leading-[1.05] tracking-[-0.045em] text-ink">
            {firstName ? (
              <>
                {firstName}, your workspace{" "}
                <span className="text-gradient">at a glance</span>
              </>
            ) : (
              <>
                Your workspace <span className="text-gradient">at a glance</span>
              </>
            )}
          </h1>
          <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-ink-muted">
            See what&apos;s connected, whether code and Jira are ready for chat, and fix anything
            that needs attention — without hunting through menus.
          </p>
          <div className="mt-6 flex flex-wrap gap-2">
            <Link
              href="/app/chat"
              className="inline-flex items-center gap-2 rounded-xl bg-brand px-4 py-2.5 text-[13px] font-medium text-white shadow-btn transition hover:bg-brand-hover"
            >
              <MessageCircle className="h-4 w-4" />
              Open chat
            </Link>
            <Link
              href="/app/projects"
              className="inline-flex items-center gap-2 rounded-xl border border-line bg-surface px-4 py-2.5 text-[13px] font-medium text-ink shadow-card transition hover:bg-elevated"
            >
              <FolderGit2 className="h-4 w-4 text-brand" />
              Projects
            </Link>
            <button
              type="button"
              onClick={() => void load()}
              className="inline-flex items-center gap-2 rounded-xl border border-line bg-surface px-4 py-2.5 text-[13px] font-medium text-ink-muted transition hover:bg-elevated hover:text-ink"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              Refresh
            </button>
          </div>
        </div>
      </section>

      {(error || note) && (
        <div
          className={cn(
            "mb-6 rounded-2xl border px-4 py-3 text-sm",
            error
              ? "border-red-200 bg-red-50 text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
              : "border-brand/20 bg-brand/5 text-ink-soft",
          )}
        >
          {error || note}
        </div>
      )}

      {/* Getting started — embedded onboarding */}
      <section className="mb-6">
        <div className="mb-3 flex items-end justify-between gap-3">
          <div>
            <h2 className="font-display text-[18px] font-semibold tracking-[-0.03em] text-ink">
              Getting started
            </h2>
            <p className="mt-1 text-[13px] text-ink-muted">
              {setupDone
                ? "Core setup looks good. Jira is optional but unlocks ticket-aware answers."
                : "Finish these in order — Prism works best when code is indexed first."}
            </p>
          </div>
        </div>
        <ol className="space-y-2">
          {steps.map((step, idx) => {
            const active = nextStep?.id === step.id;
            return (
              <li
                key={step.id}
                className={cn(
                  "flex flex-wrap items-center gap-4 rounded-2xl border px-4 py-3.5 transition",
                  active ? "border-brand/30 bg-brand/[0.04] shadow-card" : "border-line bg-surface",
                )}
              >
                <StepDot done={step.done} active={active} />
                <div className="min-w-0 flex-1">
                  <p className="text-[14px] font-medium text-ink">
                    <span className="mr-2 text-ink-faint">{idx + 1}.</span>
                    {step.title}
                  </p>
                  <p className="mt-0.5 text-[12px] text-ink-muted">{step.blurb}</p>
                </div>
                <Link
                  href={step.href}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[12px] font-medium transition",
                    step.done
                      ? "text-ink-muted hover:bg-elevated hover:text-ink"
                      : "bg-brand text-white shadow-btn hover:bg-brand-hover",
                  )}
                >
                  {step.done ? "Review" : step.cta}
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </li>
            );
          })}
        </ol>
      </section>

      <div className="grid gap-4 lg:grid-cols-12">
        {/* Agent */}
        <section
          className={cn(
            "rounded-2xl border p-5 shadow-card lg:col-span-4",
            agentOnline
              ? "border-emerald-500/25 bg-emerald-500/[0.05]"
              : "border-line bg-surface",
          )}
        >
          <div className="flex items-start gap-3">
            <div
              className={cn(
                "flex h-11 w-11 items-center justify-center rounded-2xl",
                agentOnline ? "bg-grad-mint text-emerald-800 dark:text-emerald-200" : "bg-elevated text-ink-muted",
              )}
            >
              {agentOnline ? <Wifi className="h-5 w-5" /> : <WifiOff className="h-5 w-5" />}
            </div>
            <div>
              <p className="text-[12px] font-medium text-ink-muted">Desktop agent</p>
              <p className="mt-1 font-display text-[18px] font-semibold text-ink">
                {loading ? "Checking…" : agentOnline ? "Online" : devices.length ? "Offline" : "Not paired"}
              </p>
              <p className="mt-1 text-[12px] leading-relaxed text-ink-soft">
                {agentOnline
                  ? `${onlineDevices.length} machine${onlineDevices.length === 1 ? "" : "s"} ready for local indexing.`
                  : "Pair an agent from Connections to index folders on your computer."}
              </p>
            </div>
          </div>
        </section>

        {/* Code index */}
        <section className="rounded-2xl border border-line bg-surface p-5 shadow-card lg:col-span-4">
          <div className="flex items-start gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-grad-sky text-brand">
              <FolderGit2 className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-[12px] font-medium text-ink-muted">Code index</p>
              <p className="mt-1 font-display text-[18px] font-semibold text-ink">
                {loading
                  ? "…"
                  : codeReady
                    ? `${projects.length} project${projects.length === 1 ? "" : "s"}`
                    : "Nothing indexed"}
              </p>
              <p className="mt-1 text-[12px] text-ink-soft">
                {codeReady
                  ? `${fullyIndexed} fully ready · ${projects
                      .reduce((s, p) => s + p.file_count, 0)
                      .toLocaleString()} files`
                  : github?.connected
                    ? "GitHub is connected — pick a repo in Projects."
                    : "Connect GitHub or an agent, then index a repo."}
              </p>
              <Link
                href="/app/projects"
                className="mt-3 inline-flex items-center gap-1 text-[12px] font-medium text-brand"
              >
                Open projects <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          </div>
        </section>

        {/* Jira health */}
        <section className="rounded-2xl border border-line bg-surface p-5 shadow-card lg:col-span-4">
          <div className="flex items-start gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-brand/15 bg-brand/5 text-brand">
              <Ticket className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-[12px] font-medium text-ink-muted">Jira context</p>
              <p className="mt-1 font-display text-[18px] font-semibold text-ink">
                {!jira?.connected
                  ? "Not connected"
                  : !jiraBinding
                    ? "Connected · no board"
                    : jiraFailed
                      ? "Sync failed"
                      : jiraSyncing
                        ? "Syncing…"
                        : jiraTickets > 0
                          ? `${jiraTickets.toLocaleString()} tickets`
                          : "Board linked · empty"}
              </p>
              <p className="mt-1 text-[12px] leading-relaxed text-ink-soft">
                {!jira?.connected
                  ? "Optional. Connect Jira when you want ticket-aware answers."
                  : !jiraBinding
                    ? "Open a project and link a Jira board under Work context."
                    : jiraFailed
                      ? jiraBinding.last_error?.slice(0, 90) || "Last sync failed — try again."
                      : jiraSyncing
                        ? "Prism is pulling tickets. This updates automatically."
                        : jiraTickets > 0
                          ? `${jiraBinding.external_resource_id} is ready for chat.`
                          : "Press Sync on the project page to ingest tickets."}
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                {!jira?.connected ? (
                  <Link
                    href="/app/connections/jira"
                    className="inline-flex items-center gap-1 rounded-lg bg-brand px-3 py-1.5 text-[12px] font-medium text-white"
                  >
                    Connect Jira
                  </Link>
                ) : jiraBinding && primaryProject ? (
                  <>
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={busy || jiraSyncing}
                      onClick={() => void resyncJira(false)}
                    >
                      {busy || jiraSyncing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      Sync
                    </Button>
                    <Button
                      size="sm"
                      variant="default"
                      disabled={busy || jiraSyncing}
                      onClick={() => void resyncJira(true)}
                    >
                      Full re-sync
                    </Button>
                  </>
                ) : (
                  <Link
                    href="/app/projects"
                    className="inline-flex items-center gap-1 text-[12px] font-medium text-brand"
                  >
                    Link a board <ArrowRight className="h-3 w-3" />
                  </Link>
                )}
              </div>
            </div>
          </div>
        </section>

        {/* System health — ops embedded */}
        <section
          id="system-health"
          className="scroll-mt-24 rounded-2xl border border-line bg-surface p-6 shadow-card lg:col-span-7"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="font-display text-[18px] font-semibold tracking-[-0.03em] text-ink">
                System health
              </h2>
              <p className="mt-1 text-[13px] text-ink-muted">
                Plain-English status for sync, indexing, and failed jobs
              </p>
            </div>
            {ops && (
              <span
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium",
                  ops.status === "ok"
                    ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300"
                    : "bg-amber-500/12 text-amber-800 dark:text-amber-200",
                )}
              >
                {ops.status === "ok" ? (
                  <CheckCircle2 className="h-3 w-3" />
                ) : (
                  <AlertTriangle className="h-3 w-3" />
                )}
                {ops.status === "ok" ? "All clear" : "Needs a look"}
              </span>
            )}
          </div>

          <div className="mt-5 grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-line bg-elevated/40 px-4 py-3">
              <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
                Work boards linked
              </p>
              <p className="mt-2 font-display text-[24px] font-semibold tabular-nums text-ink">
                {ops?.active_bindings ?? bindings.length}
              </p>
            </div>
            <div className="rounded-xl border border-line bg-elevated/40 px-4 py-3">
              <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
                Tickets stored
              </p>
              <p className="mt-2 font-display text-[24px] font-semibold tabular-nums text-ink">
                {(ops?.work_entities ?? jiraTickets).toLocaleString()}
              </p>
            </div>
            <div className="rounded-xl border border-line bg-elevated/40 px-4 py-3">
              <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
                Failed sync jobs
              </p>
              <p className="mt-2 font-display text-[24px] font-semibold tabular-nums text-ink">
                {(ops?.failed_sync_jobs ?? 0) + (ops?.dlq_depth ?? 0)}
              </p>
            </div>
          </div>

          <AnimatePresence mode="wait">
            {ops && (ops.failed_sync_jobs > 0 || ops.dlq_depth > 0) ? (
              <motion.div
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/25 bg-amber-500/[0.06] px-4 py-3"
              >
                <p className="text-[13px] text-ink-soft">
                  Some background syncs failed. Retrying usually clears temporary API errors.
                </p>
                <Button size="sm" variant="primary" disabled={busy} onClick={() => void retryFailedJobs()}>
                  Retry failed jobs
                </Button>
              </motion.div>
            ) : (
              <p className="mt-4 text-[13px] text-ink-muted">
                No stuck jobs. When something fails, you&apos;ll see a retry button here.
              </p>
            )}
          </AnimatePresence>

          {ops?.indexing && ops.indexing.length > 0 && (
            <div className="mt-5">
              <p className="text-[12px] font-medium text-ink-muted">Indexing by project</p>
              <ul className="mt-2 space-y-1.5">
                {ops.indexing.slice(0, 5).map((row) => (
                  <li
                    key={row.project_id}
                    className="flex items-center justify-between gap-3 rounded-xl border border-line px-3 py-2 text-[13px]"
                  >
                    <span className="truncate font-medium text-ink">{row.name}</span>
                    <span className="shrink-0 text-[11px] text-ink-faint">
                      {row.index_status || "unknown"}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        {/* Recent projects */}
        <section className="rounded-2xl border border-line bg-surface p-6 shadow-card lg:col-span-5">
          <div className="mb-4 flex items-center justify-between gap-2">
            <div>
              <h2 className="font-display text-[18px] font-semibold tracking-[-0.03em] text-ink">
                Projects
              </h2>
              <p className="mt-1 text-[13px] text-ink-muted">Jump back into indexed repos</p>
            </div>
            <Link href="/app/projects" className="text-[12px] font-medium text-brand">
              View all
            </Link>
          </div>
          {loading ? (
            <div className="space-y-2">
              {[0, 1, 2].map((i) => (
                <div key={i} className="skeleton h-14 rounded-xl" />
              ))}
            </div>
          ) : projects.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line px-4 py-8 text-center">
              <Plug className="mx-auto h-5 w-5 text-brand" />
              <p className="mt-3 text-[13px] font-medium text-ink">No projects yet</p>
              <Link
                href="/app/projects"
                className="mt-3 inline-flex text-[12px] font-medium text-brand"
              >
                Create your first project
              </Link>
            </div>
          ) : (
            <ul className="space-y-2">
              {projects.slice(0, 4).map((project) => (
                <li key={project.id}>
                  <Link
                    href="/app/projects"
                    className="flex items-center justify-between gap-3 rounded-xl border border-line px-3 py-3 transition hover:bg-elevated"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[13px] font-medium text-ink">{project.name}</p>
                      <p className="mt-0.5 text-[11px] text-ink-faint">
                        {project.file_count.toLocaleString()} files
                      </p>
                    </div>
                    {project.index_status === "ready_semantic" ? (
                      <span className="badge-emerald text-[10px]">Ready</span>
                    ) : project.index_status.startsWith("indexing") ? (
                      <span className="badge-amber text-[10px]">Indexing</span>
                    ) : (
                      <span className="badge-muted text-[10px]">{project.index_status}</span>
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </Container>
  );
}
