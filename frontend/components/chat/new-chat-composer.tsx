"use client";

import { Sparkles } from "lucide-react";
import { useState } from "react";
import { PromptInput, PromptInputSubmit, PromptInputTextarea } from "@/components/ai-elements/prompt-input";

export function NewChatComposer({
  projectName,
  onStart,
}: {
  projectName?: string;
  onStart: (text: string) => void;
}) {
  const [value, setValue] = useState("");

  const submit = () => {
    const text = value.trim();
    if (!text) return;
    onStart(text);
  };

  return (
    <div className="flex h-full flex-col items-center justify-center gap-6 px-6">
      <div className="flex flex-col items-center gap-3 text-center">
        <Sparkles className="h-8 w-8 text-brand" strokeWidth={1.5} />
        <p className="font-display text-[19px] font-semibold text-ink">
          {projectName ? `Ask anything about ${projectName}` : "Start a new conversation"}
        </p>
        <p className="max-w-sm text-[13px] text-ink-muted">
          Every reply is grounded in indexed code, memory, and work items — with citations.
        </p>
      </div>
      <PromptInput onSubmit={submit} className="w-full max-w-2xl">
        <PromptInputTextarea
          autoFocus
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="Message this project…"
          className="min-h-[56px]"
        />
        <PromptInputSubmit disabled={!value.trim()} />
      </PromptInput>
    </div>
  );
}
