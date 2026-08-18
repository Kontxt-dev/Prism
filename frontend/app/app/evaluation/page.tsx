"use client";

import { useEffect, useState } from "react";
import { BarChart3, TrendingUp, TrendingDown } from "lucide-react";
import { getStoredSession } from "@/lib/auth-storage";
import { formatApiError } from "@/lib/api";

interface EvalResult {
  query_id: string;
  resolved_work_key: string | null;
  anchor_correct: boolean;
  anchor_confidence: number;
  files_retrieved: string[];
  recall_at_5: number;
  precision_at_1: number;
  latency_ms: number;
}

interface EvalReport {
  total_queries: number;
  anchor_accuracy: number;
  mean_anchor_confidence: number;
  mean_recall_at_5: number;
  mean_precision_at_1: number;
  median_latency_ms: number;
  p95_latency_ms: number;
  results: EvalResult[];
}

export default function EvaluationPage() {
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [report, setReport] = useState<EvalReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Load latest eval report if available
    // For now, show placeholder
  }, [accessToken]);

  if (!accessToken) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="text-ink-muted">Please sign in to view evaluation metrics</p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="relative mb-8 overflow-hidden rounded-[12px] border border-line bg-surface p-6 shadow-card">
        <div className="pointer-events-none absolute inset-0 bg-canvas-glow opacity-50" />
        <div className="relative">
          <p className="eyebrow">Ops</p>
          <h1 className="mt-2 font-display text-display-sm font-semibold tracking-[-0.03em] text-ink">
            Evaluation Dashboard
          </h1>
          <p className="mt-2 text-[14px] text-ink-muted">
            Track retrieval quality metrics over time
          </p>
        </div>
      </div>

      {error && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-red-700">
          {error}
        </div>
      )}

      {/* Metrics Grid */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          title="Anchor Accuracy"
          value={report?.anchor_accuracy ? `${(report.anchor_accuracy * 100).toFixed(1)}%` : "-"}
          icon={<BarChart3 className="h-5 w-5" />}
          trend={null}
        />
        <MetricCard
          title="Mean Recall@5"
          value={report?.mean_recall_at_5 ? `${(report.mean_recall_at_5 * 100).toFixed(1)}%` : "-"}
          icon={<BarChart3 className="h-5 w-5" />}
          trend={null}
        />
        <MetricCard
          title="Mean Precision@1"
          value={report?.mean_precision_at_1 ? `${(report.mean_precision_at_1 * 100).toFixed(1)}%` : "-"}
          icon={<BarChart3 className="h-5 w-5" />}
          trend={null}
        />
        <MetricCard
          title="Median Latency"
          value={report?.median_latency_ms ? `${report.median_latency_ms.toFixed(0)}ms` : "-"}
          icon={<BarChart3 className="h-5 w-5" />}
          trend={null}
        />
      </div>

      {/* Placeholder for charts */}
      <div className="mt-6 rounded-lg border border-line bg-elevated p-6">
        <h2 className="mb-4 text-lg font-semibold text-ink">Performance Over Time</h2>
        <div className="flex h-64 items-center justify-center text-ink-muted">
          <div className="text-center">
            <BarChart3 className="mx-auto mb-2 h-12 w-12 opacity-50" />
            <p>Run evaluations to see metrics</p>
            <p className="mt-1 text-sm">Use: python scripts/run_eval.py</p>
          </div>
        </div>
      </div>

      {/* Recent Results */}
      {report && report.results.length > 0 && (
        <div className="mt-6 rounded-lg border border-line bg-elevated">
          <div className="border-b border-line px-6 py-4">
            <h2 className="text-lg font-semibold text-ink">Recent Queries</h2>
          </div>
          <div className="divide-y divide-line">
            {report.results.slice(0, 10).map((result) => (
              <div key={result.query_id} className="px-6 py-3">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-sm text-ink">{result.query_id}</span>
                  <div className="flex items-center gap-3 text-xs">
                    <span className={result.anchor_correct ? "text-green-600" : "text-red-600"}>
                      {result.anchor_correct ? "✓" : "✗"} Anchor
                    </span>
                    <span className="text-ink-muted">
                      R@5: {(result.recall_at_5 * 100).toFixed(0)}%
                    </span>
                    <span className="text-ink-muted">
                      {result.latency_ms.toFixed(0)}ms
                    </span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function MetricCard({
  title,
  value,
  icon,
  trend,
}: {
  title: string;
  value: string;
  icon: React.ReactNode;
  trend: "up" | "down" | null;
}) {
  return (
    <div className="rounded-lg border border-line bg-elevated p-4">
      <div className="flex items-center justify-between">
        <div className="text-ink-muted">{icon}</div>
        {trend && (
          <div className={trend === "up" ? "text-green-600" : "text-red-600"}>
            {trend === "up" ? (
              <TrendingUp className="h-4 w-4" />
            ) : (
              <TrendingDown className="h-4 w-4" />
            )}
          </div>
        )}
      </div>
      <div className="mt-2">
        <div className="text-2xl font-bold text-ink">{value}</div>
        <div className="text-sm text-ink-muted">{title}</div>
      </div>
    </div>
  );
}
