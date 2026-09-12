"use client";

import { useMemo } from "react";
import type { UsageStackPoint } from "@/lib/api";
import { cn } from "@/lib/utils";

/**
 * Palette for the operation axis. Ordered so the two chat operations read as
 * one family and enrichment as another — the split the page is really about.
 */
const OPERATION_COLORS: Record<string, string> = {
  "chat.answer": "#6366f1",
  "chat.tool_loop": "#818cf8",
  "chat.canvas": "#a5b4fc",
  "chat.title": "#c7d2fe",
  "chat.memory": "#8b5cf6",
  "enrich.chunk_context": "#10b981",
  "enrich.symbol_summary": "#34d399",
  "retrieval.answerability": "#f59e0b",
  "retrieval.rerank_listwise": "#fbbf24",
  "retrieval.obligations": "#fcd34d",
  "context.assemble": "#f97316",
  "work.enrich": "#06b6d4",
  "work.link_rerank": "#22d3ee",
  unknown: "#94a3b8",
};

const FALLBACK_COLOR = "#94a3b8";

export function operationColor(operation: string): string {
  return OPERATION_COLORS[operation] ?? FALLBACK_COLOR;
}

export function OPERATION_LABELS(operation: string): string {
  const [group, rest] = operation.split(".");
  if (!rest) return operation;
  const pretty = rest.replace(/_/g, " ");
  return `${group} · ${pretty}`;
}

export function formatUsd(value: number): string {
  if (!value) return "$0.00";
  if (value < 0.01) return `$${value.toFixed(5)}`;
  if (value < 1) return `$${value.toFixed(4)}`;
  return `$${value.toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function formatTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}K`;
  return value.toLocaleString();
}

interface StackedBarsProps {
  points: UsageStackPoint[];
  metric: "cost_usd" | "total_tokens";
  className?: string;
}

/**
 * Daily stacked bars, hand-rolled in SVG.
 *
 * The app carries no charting dependency, and one bar chart does not justify
 * adding one. Bars are plain rects with a native <title> tooltip so they stay
 * readable without JS and in both themes.
 */
export function StackedBars({ points, metric, className }: StackedBarsProps) {
  const { days, operations, max } = useMemo(() => {
    const byDay = new Map<string, Map<string, number>>();
    const ops = new Set<string>();
    for (const point of points) {
      const value = metric === "cost_usd" ? point.cost_usd : point.total_tokens;
      if (!value) continue;
      ops.add(point.operation);
      const row = byDay.get(point.day) ?? new Map<string, number>();
      row.set(point.operation, (row.get(point.operation) ?? 0) + value);
      byDay.set(point.day, row);
    }
    const sortedDays = [...byDay.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([day, row]) => ({
        day,
        row,
        total: [...row.values()].reduce((sum, v) => sum + v, 0),
      }));
    return {
      days: sortedDays,
      operations: [...ops].sort(),
      max: Math.max(...sortedDays.map((d) => d.total), 0),
    };
  }, [points, metric]);

  if (!days.length || max <= 0) {
    return (
      <div
        className={cn(
          "flex h-[200px] items-center justify-center text-[13px] text-ink-muted",
          className,
        )}
      >
        No Gemini calls recorded in this range.
      </div>
    );
  }

  const format = metric === "cost_usd" ? formatUsd : formatTokens;
  const gap = days.length > 45 ? 1 : 3;

  return (
    <div className={className}>
      <div className="flex h-[200px] items-end gap-[var(--bar-gap)] [--bar-gap:3px]" style={{ ["--bar-gap" as string]: `${gap}px` }}>
        {days.map(({ day, row, total }) => (
          <div
            key={day}
            className="group relative flex h-full flex-1 flex-col justify-end"
            title={`${day}\n${format(total)}`}
          >
            {operations
              .filter((op) => row.get(op))
              .map((op) => {
                const value = row.get(op) ?? 0;
                return (
                  <div
                    key={op}
                    style={{
                      height: `${(value / max) * 100}%`,
                      backgroundColor: operationColor(op),
                    }}
                    className="w-full first:rounded-t-[3px] transition-opacity group-hover:opacity-80"
                  />
                );
              })}
          </div>
        ))}
      </div>
      <div className="mt-2 flex justify-between text-[11px] tabular-nums text-ink-faint">
        <span>{days[0]?.day}</span>
        <span>{days[days.length - 1]?.day}</span>
      </div>
      <div className="mt-4 flex flex-wrap gap-x-4 gap-y-2">
        {operations.map((op) => (
          <span key={op} className="inline-flex items-center gap-1.5 text-[11px] text-ink-muted">
            <span
              className="h-2.5 w-2.5 shrink-0 rounded-[3px]"
              style={{ backgroundColor: operationColor(op) }}
            />
            {op}
          </span>
        ))}
      </div>
    </div>
  );
}

/** A single-series sparkline for the dashboard tile. */
export function Sparkline({
  values,
  className,
}: {
  values: number[];
  className?: string;
}) {
  const max = Math.max(...values, 0);
  if (!values.length || max <= 0) {
    return <div className={cn("h-8", className)} />;
  }
  const width = 120;
  const height = 32;
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const path = values
    .map((value, i) => `${i === 0 ? "M" : "L"}${(i * step).toFixed(1)},${(height - (value / max) * height).toFixed(1)}`)
    .join(" ");
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className={cn("h-8 w-[120px] overflow-visible", className)}
      preserveAspectRatio="none"
      aria-hidden
    >
      <path d={path} fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinejoin="round" />
    </svg>
  );
}
