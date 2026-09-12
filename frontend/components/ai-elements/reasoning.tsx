"use client";

import { BrainIcon, ChevronDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { MessageResponse } from "@/components/ai-elements/message";
import { cn } from "@/lib/utils";

const AUTO_CLOSE_DELAY_MS = 1000;

export function Reasoning({
  text,
  isStreaming,
  className,
}: {
  text: string;
  isStreaming: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(isStreaming);
  const hasStreamedRef = useRef(isStreaming);
  const startRef = useRef<number | null>(isStreaming ? Date.now() : null);
  const [duration, setDuration] = useState<number | null>(null);

  useEffect(() => {
    if (isStreaming) {
      hasStreamedRef.current = true;
      if (startRef.current === null) startRef.current = Date.now();
      setOpen(true);
      return;
    }
    if (startRef.current !== null) {
      setDuration(Math.max(1, Math.round((Date.now() - startRef.current) / 1000)));
      startRef.current = null;
    }
    if (hasStreamedRef.current) {
      const timer = setTimeout(() => setOpen(false), AUTO_CLOSE_DELAY_MS);
      return () => clearTimeout(timer);
    }
  }, [isStreaming]);

  if (!text) return null;

  return (
    <div
      className={cn(
        "mb-4 w-full overflow-hidden rounded-xl border border-line bg-elevated/40",
        className,
      )}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3.5 py-2.5 text-left text-[12px] font-medium text-ink-muted transition hover:text-ink"
      >
        <BrainIcon className={cn("h-4 w-4 shrink-0", isStreaming && "animate-pulse text-brand")} />
        <span className="flex-1">
          {isStreaming ? "Thinking…" : duration ? `Thought for ${duration}s` : "Thoughts"}
        </span>
        <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div className="border-t border-line px-4 py-3.5 text-[12.5px] leading-[1.7] text-ink-soft">
          <MessageResponse>{text}</MessageResponse>
        </div>
      )}
    </div>
  );
}
