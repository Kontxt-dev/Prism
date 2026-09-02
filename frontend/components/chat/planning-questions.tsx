"use client";

import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { PlanningInference, PlanningQuestion } from "@/lib/ai-sdk-stream";

const REGENERATE = "regenerate";

export function PlanningQuestions({
  questions,
  inferences,
  submitting,
  questionRound,
  onSubmit,
}: {
  questions: PlanningQuestion[];
  inferences?: PlanningInference[];
  submitting?: boolean;
  questionRound?: number;
  onSubmit: (answers: Record<string, string[]>) => void;
}) {
  const [selected, setSelected] = useState<Record<string, string[]>>({});

  useEffect(() => {
    setSelected({});
  }, [questions]);

  useEffect(() => {
    if (!questions.length) return;
    const next: Record<string, string[]> = {};
    for (const q of questions) {
      const rec = q.recommended;
      if (rec && q.options.some((o) => o.id === rec)) {
        next[q.id] = [rec];
      }
    }
    if (Object.keys(next).length) setSelected((prev) => ({ ...next, ...prev }));
  }, [questions]);

  const ready = useMemo(() => {
    if (!questions.length) return false;
    return questions.every((q) => (selected[q.id] || []).length > 0);
  }, [questions, selected]);

  const invalidOptionCounts = useMemo(
    () =>
      questions.filter((q) => q.options.filter((o) => o.id !== REGENERATE).length < 3),
    [questions],
  );

  const toggle = (q: PlanningQuestion, optionId: string) => {
    setSelected((prev) => {
      const cur = new Set(prev[q.id] || []);
      if (q.multi_select && optionId !== REGENERATE) {
        if (cur.has(optionId)) cur.delete(optionId);
        else {
          cur.delete(REGENERATE);
          cur.add(optionId);
        }
      } else {
        return { ...prev, [q.id]: [optionId] };
      }
      return { ...prev, [q.id]: Array.from(cur) };
    });
  };

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface">
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        <p className="mb-3 text-[12px] font-medium text-ink">
          Choose an option for each decision
          {questionRound != null && questionRound > 0 ? (
            <span className="ml-2 font-normal text-ink-muted">· Round {questionRound + 1}</span>
          ) : null}
        </p>
        {invalidOptionCounts.length > 0 && (
          <p className="mb-3 text-[11px] text-amber-700 dark:text-amber-300">
            Some questions have fewer than 3 options — regenerate if none fit.
          </p>
        )}
        {inferences && inferences.length > 0 && (
          <div className="mb-4 rounded-lg border border-line bg-elevated/40 p-3">
            <p className="mb-2 text-[11px] font-medium uppercase tracking-wide text-ink-muted">
              Inferred from the repo
            </p>
            <div className="flex flex-wrap gap-1.5">
              {inferences.map((inf) => (
                <span
                  key={inf.claim}
                  className="rounded-full border border-line bg-surface px-2 py-0.5 text-[11px] text-ink-soft"
                  title={
                    inf.confidence != null ? `confidence ${(inf.confidence * 100).toFixed(0)}%` : undefined
                  }
                >
                  {inf.claim}
                </span>
              ))}
            </div>
          </div>
        )}
        <div className="flex flex-col gap-4">
          {questions.map((q) => (
            <div key={q.id} className="rounded-xl border border-line bg-elevated/30 p-3 shadow-card">
              <div className="mb-2 flex items-center gap-2">
                <span className="rounded-md bg-brand/10 px-1.5 py-0.5 text-[10px] font-medium uppercase text-brand">
                  {q.header}
                </span>
              </div>
              <p className="mb-3 text-[13px] leading-relaxed text-ink">{q.question}</p>
              {q.why_blocking ? (
                <p className="mb-3 text-[12px] leading-relaxed text-ink-muted">{q.why_blocking}</p>
              ) : null}
              <div className="flex flex-col gap-2">
                {q.options.map((opt) => {
                  const isOn = (selected[q.id] || []).includes(opt.id);
                  const recommended = q.recommended === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => toggle(q, opt.id)}
                      className={cn(
                        "rounded-lg border px-3 py-2 text-left transition",
                        opt.id === REGENERATE
                          ? "border-dashed border-line bg-surface/50 text-ink-muted"
                          : isOn
                            ? "border-brand bg-brand/10 text-ink"
                            : "border-line bg-surface hover:border-brand/40 hover:bg-elevated",
                      )}
                    >
                      <span className="block text-[13px] font-medium">
                        {opt.label}
                        {recommended && opt.id !== REGENERATE ? (
                          <span className="ml-1.5 text-[10px] font-normal uppercase text-brand">
                            recommended
                          </span>
                        ) : null}
                      </span>
                      {opt.description ? (
                        <span className="mt-0.5 block text-[12px] leading-relaxed text-ink-soft">
                          {opt.description}
                        </span>
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>
      <div className="shrink-0 border-t border-line p-3">
        <Button
          type="button"
          variant="primary"
          className="w-full"
          disabled={!ready || submitting}
          onClick={() => onSubmit(selected)}
        >
          {submitting ? "Continuing…" : "Continue"}
        </Button>
      </div>
    </div>
  );
}
