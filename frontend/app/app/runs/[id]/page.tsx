"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { ScopePolicyCard } from "@/components/app/scope-policy-card";
import { StatusBadge } from "@/components/app/status-badge";
import { Container } from "@/components/ui/container";
import { getRun, listRunNodes } from "@/lib/api/tasks";
import { formatApiError } from "@/lib/api-client";
import { formatLabel, APPROVAL_MODE_LABELS, NODE_TYPE_LABELS } from "@/lib/labels";
import type { PromptNode, PromptRun } from "@/lib/types/backend";

const POLL_STATUSES = new Set([
  "pending",
  "awaiting_approval",
  "approved",
  "executing",
  "running",
]);

export default function RunDetailPage() {
  const params = useParams();
  const runId = params.id as string;

  const [run, setRun] = useState<PromptRun | null>(null);
  const [nodes, setNodes] = useState<PromptNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedNode, setExpandedNode] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [runData, nodeData] = await Promise.all([
        getRun(runId),
        listRunNodes(runId),
      ]);
      setRun(runData);
      setNodes(nodeData.sort((a, b) => (a.exec_order ?? 0) - (b.exec_order ?? 0)));
      setError(null);
    } catch (err) {
      setError(formatApiError(err, "Could not load run"));
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!run || !POLL_STATUSES.has(run.status)) return;

    const interval = setInterval(() => {
      void Promise.all([getRun(runId), listRunNodes(runId)])
        .then(([runData, nodeData]) => {
          setRun(runData);
          setNodes(nodeData.sort((a, b) => (a.exec_order ?? 0) - (b.exec_order ?? 0)));
        })
        .catch(() => {});
    }, 2500);

    return () => clearInterval(interval);
  }, [run?.status, runId]);

  if (loading) return <LoadingState message="Loading run…" />;
  if (error || !run) {
    return (
      <Container className="py-12">
        <p className="text-red-200/90">{error ?? "Run not found"}</p>
        <Link href="/app" className="mt-4 inline-block text-sm text-prism-cyan/80">
          ← Back to dashboard
        </Link>
      </Container>
    );
  }

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Prompt run"
        title="Execution plan"
        description={`${formatLabel(APPROVAL_MODE_LABELS, run.approval_mode)} approval · started ${new Date(run.created_at).toLocaleString()}`}
        action={<StatusBadge status={run.status} kind="run" />}
      />

      <div className="mt-6">
        <Link
          href={`/app/tasks/${run.task_id}`}
          className="text-sm text-prism-cyan/80 hover:text-prism-cyan"
        >
          ← View task
        </Link>
      </div>

      {run.error_message && (
        <div className="mt-6 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
          {run.error_message}
        </div>
      )}

      {run.scope_policy && (
        <div className="mt-10">
          <ScopePolicyCard policy={run.scope_policy} />
        </div>
      )}

      <div className="mt-10">
        <div className="flex items-center justify-between">
          <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
            Prompt nodes
          </p>
          <p className="font-mono text-[10px] text-white/25">{nodes.length} nodes</p>
        </div>

        {nodes.length === 0 ? (
          <div className="mt-4 glass-strong rounded-2xl p-8 text-center">
            <p className="text-sm text-white/45">
              {POLL_STATUSES.has(run.status)
                ? "Planning prompt nodes…"
                : "No prompt nodes yet for this run."}
            </p>
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            {nodes.map((node, index) => (
              <NodeCard
                key={node.id}
                node={node}
                index={index}
                expanded={expandedNode === node.id}
                onToggle={() =>
                  setExpandedNode((prev) => (prev === node.id ? null : node.id))
                }
              />
            ))}
          </div>
        )}
      </div>

      {run.completed_at && (
        <p className="mt-8 text-center font-mono text-xs text-white/30">
          Completed {new Date(run.completed_at).toLocaleString()}
        </p>
      )}
    </Container>
  );
}

function NodeCard({
  node,
  index,
  expanded,
  onToggle,
}: {
  node: PromptNode;
  index: number;
  expanded: boolean;
  onToggle: () => void;
}) {
  const prompt = node.optimized_prompt ?? node.original_prompt;

  return (
    <div className="glass-strong overflow-hidden rounded-2xl">
      <button
        type="button"
        onClick={onToggle}
        className="flex w-full items-center gap-4 px-5 py-4 text-left transition hover:bg-white/[0.02]"
      >
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] font-mono text-xs text-white/50">
          {node.exec_order ?? index + 1}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-display text-sm font-semibold text-white">
            {node.name ?? node.node_key}
          </p>
          <p className="mt-0.5 font-mono text-[10px] uppercase tracking-wider text-white/35">
            {formatLabel(NODE_TYPE_LABELS, node.node_type ?? "node")}
            {node.model && <span className="ml-2 text-white/25">· {node.model}</span>}
          </p>
        </div>
        <StatusBadge status={node.status} kind="node" />
      </button>

      {expanded && (
        <div className="border-t border-white/[0.06] px-5 py-5">
          {node.target_files.length > 0 && (
            <div className="mb-4">
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">
                Target files
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {node.target_files.map((f) => (
                  <span
                    key={f}
                    className="rounded-md border border-white/[0.08] bg-white/[0.03] px-2 py-1 font-mono text-[11px] text-white/55"
                  >
                    {f}
                  </span>
                ))}
              </div>
            </div>
          )}

          {prompt && (
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">
                {node.optimized_prompt ? "Optimized prompt" : "Prompt"}
              </p>
              <pre className="mt-2 max-h-80 overflow-auto rounded-xl border border-white/[0.06] bg-black/30 p-4 font-mono text-[12px] leading-relaxed text-white/70">
                {prompt}
              </pre>
            </div>
          )}

          {node.result_text && (
            <div className="mt-4">
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">
                Result
              </p>
              <pre className="mt-2 max-h-60 overflow-auto rounded-xl border border-emerald-400/10 bg-emerald-400/[0.03] p-4 font-mono text-[12px] leading-relaxed text-emerald-100/70">
                {node.result_text}
              </pre>
            </div>
          )}

          {node.error_message && (
            <p className="mt-4 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
              {node.error_message}
            </p>
          )}

          <div className="mt-4 flex flex-wrap gap-4 font-mono text-[10px] text-white/30">
            {node.quality_score != null && <span>Quality {node.quality_score}</span>}
            {node.tokens_used != null && <span>{node.tokens_used} tokens</span>}
            {node.latency_ms != null && <span>{node.latency_ms}ms</span>}
          </div>
        </div>
      )}
    </div>
  );
}
