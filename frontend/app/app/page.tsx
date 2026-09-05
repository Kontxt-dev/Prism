"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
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
} from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { DashboardGreeting } from "@/components/app/dashboard-greeting";
import { Sparkline, formatTokens, formatUsd } from "@/components/app/usage/usage-charts";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  formatApiError,
  getOpsHealth,
  getUsageSeries,
  getUsageSummary,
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
  type UsageSeries,
  type UsageSummary,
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

const CONNECTOR_LABELS: Record<string, string> = {
  github: "GitHub",
  jira: "Jira",
  notion: "Notion",
  linear: "Linear",
  chatgpt: "ChatGPT",
  claude: "Claude",
  sentry: "Sentry",
  cursor: "Cursor",
};

function connectorLabel(provider: string) {
  return (
    CONNECTOR_LABELS[provider] ??
    provider.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
  );
}

function StepMark({ done, active, index }: { done: boolean; active?: boolean; index: number }) {
  if (done) {
    return (
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-700 ring-1 ring-inset ring-emerald-500/25 dark:text-emerald-300">
        <CheckCircle2 className="h-4 w-4" />
      </span>
    );
  }
  return (
    <span
      className={cn(
        "flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[13px] font-semibold tabular-nums",
        active
          ? "bg-brand text-white shadow-btn"
          : "border border-line bg-elevated text-ink-faint",
      )}
    >
      {index}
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
  const [spend, setSpend] = useState<UsageSummary | null>(null);
  const [spendSeries, setSpendSeries] = useState<UsageSeries | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setError(null);
    try {
      const [p, d, c, health, usage, usageSeries] = await Promise.all([
        listProjects(accessToken),
        listAgentDevices(accessToken),
        listConnectors(accessToken).catch(() => [] as ConnectorStatus[]),
        getOpsHealth(accessToken).catch(() => null),
        getUsageSummary(accessToken).catch(() => null),
        getUsageSeries(accessToken).catch(() => null),
      ]);
      setProjects(p);
      setDevices(d);
      setConnectors(c);
      setOps(health);
      setSpend(usage);
      setSpendSeries(usageSeries);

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
  const isAdminOrOwner = user?.team?.role === "owner" || user?.team?.role === "admin";
  const teamHasReadyProject = projects.some((p) => p.index_status === "ready_semantic");
  const onlineDevices = devices.filter((d) => d.is_online);
  const agentOnline = onlineDevices.length > 0;
  const github = connectors.find((c) => c.provider === "github");
  const jira = connectors.find((c) => c.provider === "jira");
  const jiraBinding = bindings.find((b) => b.provider === "jira") ?? null;
  const primaryProject = projects[0] ?? null;
  const fullyIndexed = projects.filter((p) => p.index_status === "ready_semantic").length;
  const codeReady = fullyIndexed > 0 || projects.some((p) => p.file_count > 0);
  const totalFiles = projects.reduce((s, p) => s + p.file_count, 0);
  const jiraTickets = jiraBinding?.entity_count ?? 0;
  const jiraSyncing = ["syncing", "running", "pending", "queued"].includes(
    (jiraBinding?.sync_status || "").toLowerCase(),
  );
  const jiraFailed = (jiraBinding?.sync_status || "").toLowerCase() === "failed";
  const failedJobs = (ops?.failed_sync_jobs ?? 0) + (ops?.dlq_depth ?? 0);

  const codeSourceReady = devices.length > 0 || Boolean(github?.connected);

  const requiredSteps: SetupStep[] = useMemo(
    () => [
      !isAdminOrOwner && teamHasReadyProject
        ? {
            id: "source",
            title: "Team code index ready",
            blurb: "Your team already indexed the shared repository. Pair the Desktop Agent if you want chat to include your local changes.",
            done: true,
            href: "/app/projects",
            cta: "View projects",
          }
        : {
            id: "source",
            title: "Connect a code source",
            blurb:
              "Pair the Desktop Agent for local folders, connect GitHub for remotes, or both — Kontxt needs at least one way to reach your code.",
            done: codeSourceReady,
            href: "/app/connections",
            cta: codeSourceReady ? "Manage sources" : "Connect source",
          },
      {
        id: "index",
        title: "Index a project",
        blurb: "Pick a repository to index. Chat and Enhance search this code and return citations.",
        done: codeReady,
        href: "/app/projects",
        cta: codeReady ? "View projects" : "Index a repo",
      },
    ],
    [codeSourceReady, codeReady, isAdminOrOwner, teamHasReadyProject],
  );

  const requiredDone = requiredSteps.filter((s) => s.done).length;
  const requiredTotal = requiredSteps.length;
  const setupReady = requiredDone === requiredTotal;
  const nextStep = requiredSteps.find((s) => !s.done) ?? null;
  const progressPct = Math.round((requiredDone / requiredTotal) * 100);

  const optionalConnectors = useMemo(
    () => connectors.filter((c) => c.provider !== "github"),
    [connectors],
  );
  const connectedOptional = optionalConnectors.filter((c) => c.connected);
  const availableOptional = optionalConnectors.filter((c) => !c.connected && c.configured);
  const workEntityCount = bindings.reduce((sum, b) => sum + (b.entity_count ?? 0), 0);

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
      <DashboardGreeting firstName={firstName} />

      {(error || note) && (
        <div
          className={cn(
            "mb-6 rounded-xl border px-4 py-3 text-sm",
            error
              ? "border-red-200 bg-red-50 text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
              : "border-brand/20 bg-brand/5 text-ink-soft",
          )}
        >
          {error || note}
        </div>
      )}

      {/* Onboarding */}
      <section className="mb-8 overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge">
        <div className="border-b border-line px-5 py-5 sm:px-7 sm:py-6">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0 max-w-xl">
              <h2 className="text-[20px] font-semibold tracking-[-0.03em] text-ink sm:text-[22px]">
                {setupReady ? "You’re ready for grounded chat" : "Get to grounded chat"}
              </h2>
              <p className="mt-1.5 text-[13.5px] leading-relaxed text-ink-muted">
                {setupReady
                  ? "Core setup is done. Open Chat anytime — attach extra tools below only if they’re useful."
                  : "Two required steps. Connectors stay optional: pick only what you use."}
              </p>
            </div>
            <div className="shrink-0 rounded-xl border border-line bg-elevated/70 px-4 py-3 text-right shadow-card">
              <p className="text-[11px] font-medium text-ink-faint">Required</p>
              <p className="mt-0.5 text-[22px] font-semibold tabular-nums tracking-[-0.03em] text-ink">
                {requiredDone}
                <span className="text-[14px] font-medium text-ink-faint"> / {requiredTotal}</span>
              </p>
            </div>
          </div>

          <div className="mt-5 h-1.5 overflow-hidden rounded-full bg-elevated">
            <div
              className="h-full rounded-full bg-brand transition-[width] duration-500 ease-premium"
              style={{ width: `${progressPct}%` }}
            />
          </div>
          <p className="mt-2 text-[12px] text-ink-faint">
            {setupReady
              ? "All required steps complete"
              : nextStep
                ? `Next up: ${nextStep.title}`
                : "Keep going"}
          </p>
        </div>

        <ol className="divide-y divide-line">
          {requiredSteps.map((step, idx) => {
            const active = nextStep?.id === step.id;
            return (
              <li
                key={step.id}
                className={cn(
                  "flex flex-wrap items-center gap-4 px-5 py-4 transition-colors sm:px-7",
                  active && "bg-brand/[0.04]",
                )}
              >
                <StepMark done={step.done} active={active} index={idx + 1} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-[14px] font-semibold tracking-[-0.015em] text-ink">
                      {step.title}
                    </p>
                    {step.done ? (
                      <span className="badge-emerald text-[10px]">Done</span>
                    ) : active ? (
                      <span className="rounded-md bg-brand/15 px-1.5 py-0.5 text-[10px] font-medium text-brand">
                        Current
                      </span>
                    ) : (
                      <span className="badge-muted text-[10px]">Required</span>
                    )}
                  </div>
                  <p className="mt-1 max-w-2xl text-[12.5px] leading-relaxed text-ink-muted">
                    {step.blurb}
                  </p>
                </div>
                <Link
                  href={step.href}
                  className={cn(
                    "ix-press inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-[12.5px] font-medium transition",
                    step.done
                      ? "border border-line bg-elevated text-ink-muted hover:text-ink"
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

        <div className="border-t border-line bg-elevated/25 px-5 py-5 sm:px-7">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 max-w-xl">
              <h3 className="text-[15px] font-semibold tracking-[-0.02em] text-ink">
                Optional — enrich with connectors you care about
              </h3>
              <p className="mt-1 text-[12.5px] leading-relaxed text-ink-muted">
                Trackers, docs, and assistants are opt-in. Connect only what helps — skip the rest.
              </p>
            </div>
            <Link
              href="/app/connections"
              className="ix-press inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-2 text-[12.5px] font-medium text-ink shadow-card hover:border-brand/30"
            >
              <Plug className="h-3.5 w-3.5 text-brand" />
              Browse connections
            </Link>
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            {connectedOptional.length > 0 ? (
              connectedOptional.map((c) => (
                <span
                  key={c.provider}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-2.5 py-1.5 text-[12px] font-medium text-emerald-800 dark:text-emerald-300"
                >
                  <CheckCircle2 className="h-3 w-3" />
                  {connectorLabel(c.provider)}
                </span>
              ))
            ) : (
              <p className="text-[12.5px] text-ink-faint">No optional connectors yet — that’s fine.</p>
            )}
            {availableOptional.slice(0, 6).map((c) => (
              <Link
                key={c.provider}
                href="/app/connections"
                className="inline-flex items-center gap-1.5 rounded-lg border border-dashed border-line bg-surface/80 px-2.5 py-1.5 text-[12px] text-ink-muted transition hover:border-brand/35 hover:text-ink"
              >
                <Circle className="h-3 w-3" />
                Add {connectorLabel(c.provider)}
              </Link>
            ))}
          </div>

          {setupReady && (
            <div className="mt-5 flex flex-wrap items-center gap-3 rounded-xl border border-brand/20 bg-brand/[0.07] px-4 py-3.5">
              <p className="min-w-0 flex-1 text-[13px] leading-relaxed text-ink-soft">
                Code is indexed. Ask a question or enhance a prompt with project context.
              </p>
              <Link
                href="/app/chat"
                className="ix-press inline-flex h-9 items-center gap-1.5 rounded-lg bg-brand px-3.5 text-[12.5px] font-medium text-white shadow-btn hover:bg-brand-hover"
              >
                <MessageCircle className="h-3.5 w-3.5" />
                Open chat
              </Link>
            </div>
          )}
        </div>
      </section>

      {/* Workspace pulse — one band, not three metric cards */}
      <section className="mb-8 overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge">
        <div className="grid divide-y divide-line sm:grid-cols-3 sm:divide-x sm:divide-y-0">
          <div className="px-5 py-5 sm:px-6">
            <div className="flex items-center gap-2">
              {agentOnline ? (
                <span className="dot-online scale-90" />
              ) : (
                <span className="h-2 w-2 rounded-full bg-ink-faint/50" />
              )}
              <p className="text-[12px] font-medium text-ink-muted">Desktop agent</p>
            </div>
            <p className="mt-2 text-[20px] font-semibold tracking-[-0.03em] text-ink">
              {loading ? "…" : agentOnline ? "Online" : devices.length ? "Offline" : "Not paired"}
            </p>
            <p className="mt-1 text-[12px] leading-relaxed text-ink-soft">
              {agentOnline
                ? `${onlineDevices.length} machine${onlineDevices.length === 1 ? "" : "s"} for local indexing`
                : "Pair from Connections to index local folders"}
            </p>
          </div>

          <div className="px-5 py-5 sm:px-6">
            <p className="text-[12px] font-medium text-ink-muted">Code index</p>
            <p className="mt-2 text-[20px] font-semibold tracking-[-0.03em] text-ink">
              {loading
                ? "…"
                : codeReady
                  ? `${projects.length} project${projects.length === 1 ? "" : "s"}`
                  : "Nothing indexed"}
            </p>
            <p className="mt-1 text-[12px] leading-relaxed text-ink-soft">
              {codeReady
                ? `${fullyIndexed} ready · ${totalFiles.toLocaleString()} files`
                : github?.connected
                  ? "GitHub connected — pick a repo in Projects"
                  : "Connect a source, then index a repo"}
            </p>
            <Link
              href="/app/projects"
              className="mt-3 inline-flex items-center gap-1 text-[12px] font-medium text-brand"
            >
              Open projects <ArrowRight className="h-3 w-3" />
            </Link>
          </div>

          <div className="px-5 py-5 sm:px-6">
            <p className="text-[12px] font-medium text-ink-muted">Work context</p>
            <p className="mt-2 text-[20px] font-semibold tracking-[-0.03em] text-ink">
              {connectedOptional.length === 0
                ? "None yet"
                : workEntityCount > 0
                  ? `${workEntityCount.toLocaleString()} items`
                  : `${connectedOptional.length} linked`}
            </p>
            <p className="mt-1 text-[12px] leading-relaxed text-ink-soft">
              {connectedOptional.length === 0
                ? "Optional tools — connect only what you need"
                : workEntityCount > 0
                  ? connectedOptional.map((c) => connectorLabel(c.provider)).join(" · ")
                  : "Connected — link boards or pages from Projects"}
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              {jira?.connected && jiraBinding && primaryProject ? (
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
                  Sync Jira
                </Button>
              ) : (
                <Link
                  href="/app/connections"
                  className="inline-flex items-center gap-1 text-[12px] font-medium text-brand"
                >
                  Browse connectors <ArrowRight className="h-3 w-3" />
                </Link>
              )}
              {jiraFailed && (
                <Button
                  size="sm"
                  variant="default"
                  disabled={busy || jiraSyncing}
                  onClick={() => void resyncJira(true)}
                >
                  Full re-sync
                </Button>
              )}
            </div>
          </div>
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-12">
        <section
          id="system-health"
          className="scroll-mt-24 overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge lg:col-span-7"
        >
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-5 sm:px-6">
            <div>
              <h2 className="text-[17px] font-semibold tracking-[-0.03em] text-ink">System health</h2>
              <p className="mt-1 text-[13px] text-ink-muted">
                Sync, indexing, and failed jobs — plain English
              </p>
            </div>
            {ops && (
              <span
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-medium",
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

          <div className="grid grid-cols-3 divide-x divide-line border-b border-line">
            {[
              {
                label: "Boards linked",
                value: ops?.active_bindings ?? bindings.length,
              },
              {
                label: "Work items",
                value: (ops?.work_entities ?? jiraTickets).toLocaleString(),
              },
              {
                label: "Failed jobs",
                value: failedJobs,
              },
            ].map((cell) => (
              <div key={cell.label} className="px-4 py-4 sm:px-5">
                <p className="text-[11px] font-medium text-ink-faint">{cell.label}</p>
                <p className="mt-1.5 text-[22px] font-semibold tabular-nums tracking-[-0.03em] text-ink">
                  {cell.value}
                </p>
              </div>
            ))}
          </div>

          <div className="px-5 py-4 sm:px-6">
            {ops && failedJobs > 0 ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/25 bg-amber-500/[0.06] px-4 py-3">
                <p className="text-[13px] text-ink-soft">
                  Some background syncs failed. Retrying usually clears temporary API errors.
                </p>
                <Button size="sm" variant="primary" disabled={busy} onClick={() => void retryFailedJobs()}>
                  Retry failed jobs
                </Button>
              </div>
            ) : (
              <p className="text-[13px] text-ink-muted">
                No stuck jobs. When something fails, a retry control appears here.
              </p>
            )}

            {ops?.indexing && ops.indexing.length > 0 && (
              <ul className="mt-4 space-y-1.5">
                {ops.indexing.slice(0, 5).map((row) => (
                  <li
                    key={row.project_id}
                    className="flex items-center justify-between gap-3 rounded-lg px-1 py-2 text-[13px]"
                  >
                    <span className="truncate font-medium text-ink">{row.name}</span>
                    <span className="shrink-0 text-[11px] text-ink-faint">
                      {row.index_status || "unknown"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <section className="overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge lg:col-span-5">
          <div className="flex items-center justify-between gap-2 border-b border-line px-5 py-5 sm:px-6">
            <div>
              <h2 className="text-[17px] font-semibold tracking-[-0.03em] text-ink">
                Gemini spend
              </h2>
              <p className="mt-1 text-[13px] text-ink-muted">Last 30 days, LLM calls only</p>
            </div>
            <Link
              href="/app/usage"
              className="text-[12px] font-medium text-brand hover:text-brand-hover"
            >
              Breakdown
            </Link>
          </div>

          <div className="flex items-end justify-between gap-4 px-5 py-5 sm:px-6">
            <div>
              <p className="text-[26px] font-semibold tabular-nums tracking-[-0.03em] text-ink">
                {formatUsd(spend?.totals.cost_usd ?? 0)}
              </p>
              <p className="mt-1 text-[11px] text-ink-faint">
                {formatTokens(spend?.totals.total_tokens ?? 0)} tokens ·{" "}
                {(spend?.totals.requests ?? 0).toLocaleString()} calls
              </p>
            </div>
            <Sparkline
              className="text-brand"
              values={(spendSeries?.series ?? []).map((row) => row.cost_usd)}
            />
          </div>

          {spend && spend.by_operation.length > 0 && (
            <ul className="border-t border-line px-5 py-3 sm:px-6">
              {spend.by_operation.slice(0, 3).map((row) => (
                <li
                  key={row.key}
                  className="flex items-center justify-between gap-3 py-1.5 text-[12px]"
                >
                  <span className="truncate text-ink-muted">{row.key}</span>
                  <span className="shrink-0 tabular-nums text-ink">{formatUsd(row.cost_usd)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge lg:col-span-5">
          <div className="flex items-center justify-between gap-2 border-b border-line px-5 py-5 sm:px-6">
            <div>
              <h2 className="text-[17px] font-semibold tracking-[-0.03em] text-ink">Projects</h2>
              <p className="mt-1 text-[13px] text-ink-muted">Jump back into indexed repos</p>
            </div>
            <Link
              href="/app/projects"
              className="text-[12px] font-medium text-brand hover:text-brand-hover"
            >
              View all
            </Link>
          </div>

          <div className="px-3 py-3 sm:px-4">
            {loading ? (
              <div className="space-y-2 px-1">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="skeleton h-14 rounded-lg" />
                ))}
              </div>
            ) : projects.length === 0 ? (
              <div className="px-3 py-10 text-center">
                <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-elevated shadow-card">
                  <Plug className="h-4 w-4 text-brand" />
                </div>
                <p className="mt-3 text-[13px] font-medium text-ink">No projects yet</p>
                <Link
                  href="/app/projects"
                  className="mt-2 inline-flex text-[12px] font-medium text-brand"
                >
                  Create your first project
                </Link>
              </div>
            ) : (
              <ul className="space-y-0.5">
                {projects.slice(0, 5).map((project) => (
                  <li key={project.id}>
                    <Link
                      href="/app/projects"
                      className="ix-press flex items-center justify-between gap-3 rounded-lg px-3 py-3 transition-colors hover:bg-elevated/80"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-[13px] font-medium tracking-[-0.01em] text-ink">
                          {project.name}
                        </p>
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
          </div>
        </section>
      </div>
    </Container>
  );
}
