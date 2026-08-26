"use client";

import { MessageCircle, Sparkles } from "lucide-react";
import { useRef, useState, type Ref } from "react";
import { PromptInput, PromptInputSubmit, PromptInputTextarea } from "@/components/ai-elements/prompt-input";
import { cn } from "@/lib/utils";

const CHAT_SUGGESTIONS = [
  "Where is authentication handled?",
  "How does indexing work?",
  "Find the main API entry points",
];

const ENHANCE_SUGGESTIONS = [
  "Add a new API endpoint for…",
  "Fix a bug where…",
  "Refactor this to…",
  "Write tests for…",
];

export const TARGET_AGENT_OPTIONS = [
  { value: "generic", label: "Any agent" },
  { value: "claude_code", label: "Claude Code" },
  { value: "cursor", label: "Cursor" },
  { value: "copilot", label: "Copilot" },
] as const;

export type TargetAgent = (typeof TARGET_AGENT_OPTIONS)[number]["value"];

export function NewChatComposer({
  projectName,
  onStart,
  variant = "chat",
  error,
  textareaRef,
  targetAgent,
  onTargetAgentChange,
}: {
  projectName?: string;
  onStart: (text: string) => void;
  variant?: "chat" | "enhance";
  error?: string | null;
  textareaRef?: Ref<HTMLTextAreaElement>;
  /** enhance variant only: which coding agent the composed prompt should target. */
  targetAgent?: TargetAgent;
  onTargetAgentChange?: (agent: TargetAgent) => void;
}) {
  const [value, setValue] = useState("");
  const localRef = useRef<HTMLTextAreaElement>(null);
  const isEnhance = variant === "enhance";
  const suggestions = isEnhance ? ENHANCE_SUGGESTIONS : CHAT_SUGGESTIONS;

  const submit = () => {
    const text = value.trim();
    if (!text) return;
    onStart(text);
  };

  const fillSuggestion = (text: string) => {
    setValue(text);
    requestAnimationFrame(() => {
      const el =
        (textareaRef && typeof textareaRef !== "function" ? textareaRef.current : null) ??
        localRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    });
  };

  return (
    <div className="relative flex h-full min-h-0 flex-col items-center justify-center overflow-hidden px-6 py-10">
      <div
        className="pointer-events-none absolute inset-0 opacity-90"
        style={{
          background:
            "radial-gradient(ellipse 55% 45% at 50% 28%, rgb(var(--brand) / 0.12), transparent 70%)",
        }}
      />

      <div className="relative flex w-full max-w-2xl flex-col items-center gap-7">
        <div className="flex flex-col items-center gap-3 text-center">
          <div
            className={cn(
              "flex h-14 w-14 items-center justify-center rounded-2xl border shadow-card",
              "border-brand/20 bg-brand-soft",
            )}
          >
            {isEnhance ? (
              <Sparkles className="h-7 w-7 text-brand" strokeWidth={1.5} />
            ) : (
              <MessageCircle className="h-7 w-7 text-brand" strokeWidth={1.5} />
            )}
          </div>
          <div className="space-y-1.5">
            <h2 className="text-[22px] font-semibold tracking-[-0.035em] text-ink sm:text-[24px]">
              {isEnhance
                ? projectName
                  ? `Enhance a prompt for ${projectName}`
                  : "Enhance a prompt"
                : projectName
                  ? `Ask anything about ${projectName}`
                  : "Start a new conversation"}
            </h2>
            <p className="mx-auto max-w-md text-[13.5px] leading-relaxed text-ink-muted">
              {isEnhance
                ? "Describe the change — Kontxt drafts an evidence-grounded prompt you can refine and hand to any coding agent."
                : "Replies are grounded in indexed code, memory, and work items — with citations."}
            </p>
          </div>
        </div>

        {error && (
          <div className="w-full max-w-md rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
            {error}
          </div>
        )}

        {isEnhance && onTargetAgentChange && (
          <div className="flex flex-wrap items-center justify-center gap-1.5">
            <span className="text-[11px] text-ink-faint">Target:</span>
            {TARGET_AGENT_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                onClick={() => onTargetAgentChange(opt.value)}
                className={cn(
                  "rounded-full border px-2.5 py-1 text-[11.5px] font-medium transition",
                  (targetAgent ?? "generic") === opt.value
                    ? "border-brand/30 bg-brand-soft text-brand"
                    : "border-line bg-surface/80 text-ink-muted hover:border-brand/20 hover:text-ink",
                )}
              >
                {opt.label}
              </button>
            ))}
          </div>
        )}

        <PromptInput onSubmit={submit} className="composer-shell w-full gap-2 p-2 sm:p-2.5">
          <PromptInputTextarea
            ref={textareaRef ?? localRef}
            autoFocus
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder={
              isEnhance ? "Describe what you want to build or fix…" : "Message this project…"
            }
            className="min-h-[64px] border-0 bg-transparent shadow-none focus:shadow-none"
          />
          <PromptInputSubmit disabled={!value.trim()} />
        </PromptInput>

        <div className="flex flex-wrap items-center justify-center gap-2">
          {suggestions.map((hint) => (
            <button
              key={hint}
              type="button"
              onClick={() => fillSuggestion(hint)}
              className="ix-press rounded-lg border border-line bg-surface/80 px-3 py-1.5 text-[12px] text-ink-muted shadow-card transition hover:border-brand/30 hover:bg-elevated hover:text-ink"
            >
              {hint}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
