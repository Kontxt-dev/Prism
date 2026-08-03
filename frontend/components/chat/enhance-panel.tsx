"use client";

import { Check, Copy, Send, Sparkles } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { enhancePrompt, formatApiError, type EnhancePromptResult } from "@/lib/api";
import { cn } from "@/lib/utils";

export function EnhancePanel({
  accessToken,
  projectId,
  onSendToChat,
  onEnhanced,
}: {
  accessToken: string;
  projectId: string;
  onSendToChat: (prompt: string) => void;
  onEnhanced?: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [result, setResult] = useState<EnhancePromptResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const submit = async () => {
    const text = draft.trim();
    if (!text || loading) return;
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      const res = await enhancePrompt(accessToken, { project_id: projectId, draft_text: text });
      setResult(res);
      onEnhanced?.();
    } catch (err) {
      setError(formatApiError(err, "Failed to build enhanced prompt"));
    } finally {
      setLoading(false);
    }
  };

  const copy = async () => {
    if (!result) return;
    await navigator.clipboard.writeText(result.prompt);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="flex h-full flex-col gap-4 overflow-y-auto px-1 py-2">
      <div>
        <p className="text-[12px] font-medium text-ink-muted">Draft question</p>
        <Textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Type a raw question — Prism will attach the evidence & rules block for you…"
          className="mt-2 min-h-[100px]"
        />
        <div className="mt-2 flex justify-end">
          <Button variant="primary" size="md" onClick={() => void submit()} disabled={loading || !draft.trim()}>
            <Sparkles className="h-4 w-4" />
            {loading ? "Building…" : "Enhance prompt"}
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
          {error}
        </div>
      )}

      {result && (
        <div className="flex min-h-0 flex-1 flex-col rounded-2xl border border-line bg-surface shadow-card">
          <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
              {result.query_class && <span className="badge-muted">{result.query_class}</span>}
              <span className="badge-muted">confidence {result.confidence.toFixed(2)}</span>
            </div>
            <div className="flex gap-2">
              <Button variant="ghost" size="sm" onClick={() => void copy()}>
                {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? "Copied" : "Copy"}
              </Button>
              <Button variant="cyan" size="sm" onClick={() => onSendToChat(result.prompt)}>
                <Send className="h-3.5 w-3.5" />
                Send to Chat
              </Button>
            </div>
          </div>
          <pre
            className={cn(
              "flex-1 overflow-auto whitespace-pre-wrap break-words px-4 py-3 text-[12.5px] leading-relaxed text-ink-soft",
            )}
          >
            {result.prompt}
          </pre>
          {result.warnings.length > 0 && (
            <div className="border-t border-line px-4 py-2.5">
              <p className="text-[11px] font-medium text-ink-muted">Warnings</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px] text-amber-700">
                {result.warnings.slice(0, 4).map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
