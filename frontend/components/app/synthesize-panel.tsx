"use client";

import { useState } from "react";
import { Check, Copy, Loader2, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { formatApiError } from "@/lib/api-client";
import { synthesizePrompt, type SynthesizeResponse } from "@/lib/api/synthesis";

export function SynthesizePanel({
  projectId,
  taskText,
  taskType = "feature",
}: {
  projectId: string | null;
  taskText: string;
  taskType?: "fix" | "feature" | "refactor" | "explain";
}) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SynthesizeResponse | null>(null);
  const [copied, setCopied] = useState(false);

  const generate = async () => {
    if (!projectId || !taskText.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await synthesizePrompt(projectId, {
        task: taskText.trim(),
        task_type: taskType,
        output_format: "cursor",
      });
      setResult(res);
    } catch (err) {
      setError(formatApiError(err, "Could not generate prompt"));
    } finally {
      setLoading(false);
    }
  };

  const copyPrompt = async () => {
    if (!result?.prompt) return;
    await navigator.clipboard.writeText(result.prompt);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  if (!projectId) {
    return (
      <p className="text-sm text-white/45">
        Connect a project in Cursor first — synthesis needs an indexed codebase.
      </p>
    );
  }

  return (
    <div className="space-y-4">
      <Button
        type="button"
        onClick={() => void generate()}
        disabled={loading || !taskText.trim()}
        className="bg-white text-void hover:bg-white/90 disabled:opacity-60"
      >
        {loading ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            Generating prompt…
          </>
        ) : (
          <>
            <Sparkles className="mr-2 h-4 w-4" />
            Generate Cursor prompt
          </>
        )}
      </Button>

      {error && (
        <p className="rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
          {error}
        </p>
      )}

      {result && (
        <div className="space-y-4 rounded-2xl border border-prism-cyan/15 bg-prism-cyan/[0.03] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-prism-cyan/70">
                Paste-ready prompt
              </p>
              <p className="mt-1 text-xs text-white/45">
                {result.targets_count} target(s) · confidence{" "}
                {Math.round(result.confidence * 100)}%
              </p>
            </div>
            <Button
              type="button"
              onClick={() => void copyPrompt()}
              className="glass h-9 gap-2 text-sm text-white/80"
            >
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              {copied ? "Copied" : "Copy prompt"}
            </Button>
          </div>

          <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap rounded-xl border border-white/[0.06] bg-black/30 p-4 font-mono text-[12px] leading-relaxed text-white/80">
            {result.prompt}
          </pre>

          {result.change_plan.primary_targets.length > 0 && (
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
                Primary targets
              </p>
              <ul className="mt-2 space-y-2">
                {result.change_plan.primary_targets.map((t) => (
                  <li
                    key={`${t.path}:${t.line_start}`}
                    className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2 text-sm"
                  >
                    <span className="font-mono text-prism-cyan/80">
                      {t.path}:{t.line_start}
                    </span>
                    {t.symbol_name && (
                      <span className="text-white/40"> · {t.symbol_name}</span>
                    )}
                    <p className="mt-1 text-white/55">{t.instruction}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.clarifying_questions.length > 0 && (
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-amber-200/60">
                Clarifying questions
              </p>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-white/55">
                {result.clarifying_questions.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
