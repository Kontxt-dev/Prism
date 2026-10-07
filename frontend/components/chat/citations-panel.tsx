"use client";

import { ChevronDown, ChevronUp } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/utils";

export interface RetrievedContext {
  symbols?: { qualified_name?: string; file_path?: string; lines?: string; summary?: string }[];
  pack?: { definitions?: { qualified_name?: string; file_path?: string; start_line?: number; end_line?: number }[] };
  confidence?: number;
  confidence_breakdown?: { anchor?: number; code_relevance?: number; coverage?: number };
  work_items?: Array<{
    work_key?: string;
    title?: string;
    status?: string;
    url?: string;
    provider?: string;
    code_targets?: any[];
  }>;
  work_source?: string;
  anchor_alternatives?: Array<{ work_key: string; title: string; score: number }>;
  retrieval_strategy?: string;
  query_class?: string | null;
  task_kind?: string;
  mode?: string;
  canvas_stripped?: boolean;
  warnings?: string[];
  answerability?: { answerable?: boolean; reason?: string; llm_reason?: string };
  contradictions?: string[];
  verification?: {
    ok?: boolean;
    abstain?: boolean;
    status?: string;
    confidence?: number;
    stripped?: boolean;
    violations?: string[];
    missing_obligations?: string[];
    unsupported_claims?: string[];
    citation_precision?: number;
    obligation_coverage?: { coverage_ratio?: number; complete?: boolean };
    finish_reason?: string | null;
    continued?: boolean;
    chars?: number;
  };
}

export function CitationsPanel({ context }: { context: RetrievedContext }) {
  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<"code" | "work" | "trace">("code");
  const symbols = context.symbols ?? [];
  const definitions = context.pack?.definitions ?? [];
  const warnings = context.warnings ?? [];
  const workItems = context.work_items ?? [];
  const confidence = context.confidence ?? 0;
  const breakdown = context.confidence_breakdown;
  const ansReason = context.answerability?.reason || context.answerability?.llm_reason || "";
  const timeoutDegraded = /judge_timeout_degraded|llm_timeout_heuristic_fallback|llm_empty_heuristic_fallback/.test(
    ansReason,
  );
  const answerable = context.answerability?.answerable !== false || timeoutDegraded;
  const warningHeavy = warnings.some((w) =>
    /incomplete|no retrieval|insufficient|do not invent|skewed toward|little or no source/i.test(w)
    && !/judge_timeout_degraded|evidence-strength heuristic/i.test(w),
  );
  const codeEmpty = symbols.length === 0 && definitions.length === 0;
  const workOnly = codeEmpty && workItems.length > 0;

  const verification = context.verification;
  const verifiedAbstain = verification?.abstain === true || verification?.status === "insufficient_evidence";
  const verifiedComplete = verification?.status === "verified_complete";
  const incompleteGeneration = verification?.status === "incomplete_generation";

  const canvasStripped = context.canvas_stripped === true || verification?.stripped === true;
  const scaffoldMode = context.mode === "scaffold";

  if (!symbols.length && !definitions.length && !warnings.length && !workItems.length && !verification && !context.task_kind) return null;

  // Cap display confidence when evidence is thin or contradicted by warnings.
  let displayConfidence = typeof verification?.confidence === "number" ? verification.confidence : confidence;
  if ((!answerable && !timeoutDegraded) || (warningHeavy && !timeoutDegraded) || verifiedAbstain) {
    displayConfidence = Math.min(displayConfidence, 0.45);
  }
  if (workOnly) displayConfidence = Math.min(displayConfidence, 0.55);
  if (codeEmpty && !workItems.length) displayConfidence = Math.min(displayConfidence, 0.4);
  if (verifiedComplete) displayConfidence = Math.max(displayConfidence, confidence);
  if (incompleteGeneration) displayConfidence = Math.min(displayConfidence, 0.55);

  const confidenceBadge =
    verifiedAbstain
      ? { label: "abstained", className: "bg-red-500/10 text-red-700 border-red-200" }
      : incompleteGeneration
        ? { label: "incomplete", className: "bg-yellow-500/10 text-yellow-700 border-yellow-200" }
      : displayConfidence >= 0.8
        ? { label: "verified", className: "bg-green-500/10 text-green-700 border-green-200" }
        : displayConfidence >= 0.5
          ? { label: "partial", className: "bg-yellow-500/10 text-yellow-700 border-yellow-200" }
          : { label: "low — verify", className: "bg-red-500/10 text-red-700 border-red-200" };

  const sourceCount = symbols.length + workItems.length;

  return (
    <div className="mt-2 w-full rounded-xl border border-line bg-elevated/40">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-[11px] font-medium text-ink-muted"
      >
        <span className="flex items-center gap-2">
          Evidence · {sourceCount} source{sourceCount === 1 ? "" : "s"}
          {typeof confidence === "number" && (
            <span className={cn("rounded-md border px-1.5 py-0.5 text-[10px]", confidenceBadge.className)}>
              {confidenceBadge.label}
            </span>
          )}
          {context.answerability?.answerable === false && !timeoutDegraded && (
            <span className="badge-muted text-[10px]">insufficient</span>
          )}
          {timeoutDegraded && (
            <span className="badge-muted text-[10px]">judge degraded</span>
          )}
          {context.task_kind && (
            <span className="badge-muted text-[10px]">{context.task_kind}</span>
          )}
          {scaffoldMode && (
            <span className="badge-muted text-[10px]">scaffold</span>
          )}
          {canvasStripped && (
            <span className="rounded-md border border-amber-200 bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-800">
              stripped canvas
            </span>
          )}
        </span>
        {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
      </button>
      {open && (
        <div className="border-t border-line">
          <div className="flex gap-2 border-b border-line px-3 pt-2">
            <button
              type="button"
              onClick={() => setActiveTab("code")}
              className={cn(
                "px-2 py-1 text-[10.5px] font-medium",
                activeTab === "code" ? "border-b-2 border-brand text-brand" : "text-ink-muted",
              )}
            >
              Code ({symbols.length})
            </button>
            {workItems.length > 0 && (
              <button
                type="button"
                onClick={() => setActiveTab("work")}
                className={cn(
                  "px-2 py-1 text-[10.5px] font-medium",
                  activeTab === "work" ? "border-b-2 border-brand text-brand" : "text-ink-muted",
                )}
              >
                Work ({workItems.length})
              </button>
            )}
            <button
              type="button"
              onClick={() => setActiveTab("trace")}
              className={cn(
                "px-2 py-1 text-[10.5px] font-medium",
                activeTab === "trace" ? "border-b-2 border-brand text-brand" : "text-ink-muted",
              )}
            >
              Trace
            </button>
          </div>

          <div className="px-3 py-2">
            {activeTab === "code" && (
              <div className="divide-y divide-line">
                {symbols.slice(0, 8).map((s, i) => (
                  <div key={i} className="py-1.5 text-[11px] text-ink-soft">
                    <p className="font-medium text-ink">{s.qualified_name || s.file_path}</p>
                    <p className="text-ink-muted">
                      {s.file_path}
                      {s.lines ? `:${s.lines}` : ""}
                    </p>
                    {s.summary && <p className="mt-0.5 text-ink-faint">{s.summary}</p>}
                  </div>
                ))}
                {definitions.slice(0, 3).map((d, i) => (
                  <div key={`d-${i}`} className="py-1.5 text-[11px] text-ink-muted">
                    {d.file_path}
                    {d.start_line ? `:${d.start_line}` : ""}
                    {d.qualified_name ? ` — ${d.qualified_name}` : ""}
                  </div>
                ))}
              </div>
            )}

            {activeTab === "work" && (
              <div className="space-y-2 text-[11px]">
                {workItems.map((item, i) => (
                  <div key={i} className="rounded border border-line p-2">
                    <p className="font-medium text-ink">
                      {item.work_key || "Work"}: {item.title}
                      {item.provider && (
                        <span className="ml-1.5 font-normal text-ink-faint">
                          [{item.provider}]
                        </span>
                      )}
                    </p>
                    {item.status && <p className="text-ink-muted">Status: {item.status}</p>}
                    {item.url && (
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-brand hover:underline"
                      >
                        View →
                      </a>
                    )}
                  </div>
                ))}
              </div>
            )}

            {activeTab === "trace" && (
              <div className="space-y-1 font-mono text-[10.5px] text-ink-muted">
                <div>Strategy: {context.retrieval_strategy || "code_only"}</div>
                {breakdown && (
                  <>
                    <div>Anchor: {(breakdown.anchor ?? 0).toFixed(2)}</div>
                    <div>Code: {(breakdown.code_relevance ?? 0).toFixed(2)}</div>
                    <div>Coverage: {(breakdown.coverage ?? 0).toFixed(2)}</div>
                  </>
                )}
                {context.work_source && <div>Work source: {context.work_source}</div>}
                {verification && (
                  <>
                    <div>Verify status: {verification.status || (verification.abstain ? "abstain" : "ok")}</div>
                    {typeof verification.citation_precision === "number" && (
                      <div>Citation precision: {verification.citation_precision.toFixed(2)}</div>
                    )}
                    {typeof verification.obligation_coverage?.coverage_ratio === "number" && (
                      <div>
                        Obligation coverage: {verification.obligation_coverage.coverage_ratio.toFixed(2)}
                      </div>
                    )}
                    {(verification.missing_obligations || []).length > 0 && (
                      <div>Missing: {(verification.missing_obligations || []).slice(0, 4).join(", ")}</div>
                    )}
                  </>
                )}
              </div>
            )}

            {warnings.length > 0 && (
              <ul className="mt-2 list-disc space-y-1 pl-4 text-[11px] text-amber-700">
                {warnings.slice(0, 4).map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
