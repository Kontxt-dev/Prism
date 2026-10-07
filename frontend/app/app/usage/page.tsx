"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Download, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { StackedBars, formatTokens, formatUsd } from "@/components/app/usage/usage-charts";
import {
  ClaudeCodeUsageTable,
  TeamUsageTable,
  TokenBreakdownTable,
} from "@/components/app/usage/usage-tables";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  downloadUsageCsv,
  formatApiError,
  getClaudeCodeUsageSummary,
  getTeamUsage,
  getUsageSeries,
  getUsageSummary,
  type ClaudeCodeUsageSummary,
  type TeamUsage,
  type UsageRange,
  type UsageSeries,
  type UsageSummary,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

const RANGE_PRESETS = [
  { days: 7, label: "7d" },
  { days: 30, label: "30d" },
  { days: 90, label: "90d" },
] as const;

function isoDay(offsetDays: number): string {
  const date = new Date();
  date.setUTCDate(date.getUTCDate() - offsetDays);
  return date.toISOString().slice(0, 10);
}

function Kpi({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="px-4 py-4 sm:px-5">
      <p className="text-[11px] font-medium text-ink-faint">{label}</p>
      <p className="mt-1.5 text-[22px] font-semibold tabular-nums tracking-[-0.03em] text-ink">
        {value}
      </p>
      {hint && <p className="mt-0.5 text-[11px] text-ink-faint">{hint}</p>}
    </div>
  );
}

function Panel({
  title,
  description,
  action,
  children,
  className,
}: {
  title: string;
  description?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section
      className={cn(
        "overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge",
        className,
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-4 sm:px-6">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.02em] text-ink">{title}</h2>
          {description && <p className="mt-0.5 text-[12px] text-ink-muted">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export default function UsagePage() {
  const { user } = useAuth();
  const [days, setDays] = useState<number>(30);
  const [metric, setMetric] = useState<"cost_usd" | "total_tokens">("cost_usd");
  const [tab, setTab] = useState<"me" | "team">("me");
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [series, setSeries] = useState<UsageSeries | null>(null);
  const [team, setTeam] = useState<TeamUsage | null>(null);
  const [claudeCode, setClaudeCode] = useState<ClaudeCodeUsageSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const teamRole = user?.team?.role;
  const canSeeTeam = teamRole === "owner" || teamRole === "admin";

  const range: UsageRange = useMemo(
    () => ({ from: isoDay(days - 1), to: isoDay(0) }),
    [days],
  );

  const load = useCallback(async () => {
    const session = getStoredSession();
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const [nextSummary, nextSeries] = await Promise.all([
        getUsageSummary(session.accessToken, range),
        getUsageSeries(session.accessToken, range),
      ]);
      setSummary(nextSummary);
      setSeries(nextSeries);
      // Independent panel, own failure mode: a Claude Code read failing
      // must not blank out the Gemini usage view above it.
      try {
        setClaudeCode(await getClaudeCodeUsageSummary(session.accessToken, range));
      } catch {
        setClaudeCode(null);
      }
      if (canSeeTeam) {
        // A team read failing must not blank out the personal view.
        try {
          setTeam(await getTeamUsage(session.accessToken, range));
        } catch {
          setTeam(null);
        }
      }
    } catch (err) {
      setError(formatApiError(err, "Could not load usage."));
    } finally {
      setLoading(false);
    }
  }, [range, canSeeTeam]);

  useEffect(() => {
    void load();
  }, [load]);

  const exportCsv = useCallback(async () => {
    const session = getStoredSession();
    if (!session) return;
    try {
      const blob = await downloadUsageCsv(session.accessToken, range, tab);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `gemini-usage-${tab}-${range.from}-${range.to}.csv`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(formatApiError(err, "Export failed."));
    }
  }, [range, tab]);

  const totals = tab === "team" && team ? team.totals : summary?.totals;
  const operationRows = tab === "team" && team ? team.by_operation : summary?.by_operation ?? [];

  return (
    <Container className="space-y-4 py-6">
      <PageHeader
        eyebrow="Costs"
        title="Gemini usage"
        description="Tokens and spend for Vertex Gemini calls, split by what they were spent on. Embedding and rerank spend is billed separately and is not included here."
        action={
          <div className="flex items-center gap-2">
            <Button size="sm" variant="ghost" disabled={loading} onClick={() => void load()}>
              <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              Refresh
            </Button>
            <Button size="sm" variant="default" onClick={() => void exportCsv()}>
              <Download className="h-3.5 w-3.5" />
              CSV
            </Button>
          </div>
        }
      />

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-amber-500/25 bg-amber-500/[0.06] px-4 py-3 text-[13px] text-ink-soft">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
          {error}
        </div>
      )}

      {summary && !summary.priced && (
        <div className="flex items-center gap-2 rounded-xl border border-amber-500/25 bg-amber-500/[0.06] px-4 py-3 text-[13px] text-ink-soft">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
          No price is configured for the models used in this range, so token counts are exact but
          cost reads as zero. Set <code className="font-mono text-[12px]">LLM_PRICING_JSON</code> to
          fix it.
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-lg border border-line bg-surface p-0.5">
          {RANGE_PRESETS.map((preset) => (
            <button
              key={preset.days}
              type="button"
              onClick={() => setDays(preset.days)}
              className={cn(
                "rounded-[6px] px-3 py-1.5 text-[12px] font-medium transition-colors",
                days === preset.days
                  ? "bg-surface-muted text-ink"
                  : "text-ink-muted hover:text-ink",
              )}
            >
              {preset.label}
            </button>
          ))}
        </div>

        {canSeeTeam && (
          <div className="inline-flex rounded-lg border border-line bg-surface p-0.5">
            {(["me", "team"] as const).map((value) => (
              <button
                key={value}
                type="button"
                onClick={() => setTab(value)}
                className={cn(
                  "rounded-[6px] px-3 py-1.5 text-[12px] font-medium transition-colors",
                  tab === value ? "bg-surface-muted text-ink" : "text-ink-muted hover:text-ink",
                )}
              >
                {value === "me" ? "My usage" : team?.team_name ?? "Team"}
              </button>
            ))}
          </div>
        )}
      </div>

      <section className="grid grid-cols-2 divide-line overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge sm:grid-cols-3 sm:divide-x lg:grid-cols-5">
        <Kpi label="Cost" value={formatUsd(totals?.cost_usd ?? 0)} hint={`last ${days} days`} />
        <Kpi label="Total tokens" value={formatTokens(totals?.total_tokens ?? 0)} />
        <Kpi
          label="Thinking tokens"
          value={formatTokens(totals?.thoughts_tokens ?? 0)}
          hint="billed as output"
        />
        <Kpi label="Calls" value={(totals?.requests ?? 0).toLocaleString()} />
        <Kpi
          label="Avg cost / call"
          value={formatUsd(totals?.avg_cost_usd ?? 0)}
          hint={
            totals?.cache_hit_ratio
              ? `${(totals.cache_hit_ratio * 100).toFixed(0)}% input cached`
              : undefined
          }
        />
      </section>

      <Panel
        title="Daily spend"
        description="Stacked by operation"
        action={
          <div className="inline-flex rounded-lg border border-line p-0.5">
            {(
              [
                ["cost_usd", "Cost"],
                ["total_tokens", "Tokens"],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setMetric(value)}
                className={cn(
                  "rounded-[6px] px-2.5 py-1 text-[11px] font-medium transition-colors",
                  metric === value ? "bg-surface-muted text-ink" : "text-ink-muted hover:text-ink",
                )}
              >
                {label}
              </button>
            ))}
          </div>
        }
      >
        <div className="px-5 py-5 sm:px-6">
          <StackedBars points={series?.stacked ?? []} metric={metric} />
        </div>
      </Panel>

      {tab === "team" && team ? (
        <Panel
          title="Spend by member"
          description={`${team.members.length} member${team.members.length === 1 ? "" : "s"} with recorded usage`}
        >
          <TeamUsageTable rows={team.members} />
        </Panel>
      ) : null}

      <Panel
        title="Where the tokens went"
        description="Input, cached input, output and thinking are priced differently"
      >
        <TokenBreakdownTable rows={operationRows} label="Operation" showSwatch />
      </Panel>

      {tab === "me" && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Panel title="By model" description="Cost is computed from the served model version">
            <TokenBreakdownTable rows={summary?.by_model ?? []} label="Model" />
          </Panel>
          <Panel title="By project" description="Includes background indexing you did not trigger">
            <TokenBreakdownTable
              rows={summary?.by_project ?? []}
              label="Project"
              emptyMessage="No project-scoped usage in this range."
            />
          </Panel>
        </div>
      )}

      {tab === "me" && claudeCode && claudeCode.by_model.length > 0 && (
        <Panel
          title="Claude Code"
          description="Tokens burned by your Claude Code CLI sessions, by model. No cost: Claude Code hooks don't expose pricing, only token counts."
        >
          <section className="grid grid-cols-2 divide-line border-b border-line sm:grid-cols-3">
            <Kpi label="Total tokens" value={formatTokens(claudeCode.totals.total_tokens)} hint={`last ${days} days`} />
            <Kpi label="Messages" value={claudeCode.totals.message_count.toLocaleString()} />
            <Kpi label="Output tokens" value={formatTokens(claudeCode.totals.output_tokens)} />
          </section>
          <ClaudeCodeUsageTable rows={claudeCode.by_model} />
        </Panel>
      )}

      {summary && (
        <p className="px-1 text-[11px] text-ink-faint">
          Prices from <span className="font-mono">{summary.pricing_version}</span>. Reconcile against
          your Vertex billing export before invoicing.
        </p>
      )}
    </Container>
  );
}
