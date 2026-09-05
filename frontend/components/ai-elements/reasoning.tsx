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
    <div className={cn("mb-3", className)}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 text-[11.5px] font-medium text-ink-muted transition hover:text-ink"
      >
        <BrainIcon className="h-3.5 w-3.5" />
        <span>
          {isStreaming ? "Thinking…" : duration ? `Thought for ${duration}s` : "Thoughts"}
        </span>
        <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div className="mt-2 border-l-2 border-line pl-3 text-[12px] leading-relaxed text-ink-muted">
          <MessageResponse>{text}</MessageResponse>
        </div>
      )}
    </div>
  );
}
