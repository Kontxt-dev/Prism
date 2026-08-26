"use client";

import { AnimatePresence, motion } from "framer-motion";
import { Link2, Search, Sparkles, type LucideIcon } from "lucide-react";
import { ease } from "@/lib/motion";
import { cn } from "@/lib/utils";

const STEPS: { key: string; label: string; icon: LucideIcon }[] = [
  { key: "searching", label: "Searching the codebase…", icon: Search },
  { key: "grounding", label: "Grounding evidence…", icon: Link2 },
  { key: "streaming", label: "Composing your prompt…", icon: Sparkles },
];

function stepIndexFor(state: string | null): number {
  if (state === "grounding") return 1;
  if (state === "streaming" || state === "continuing") return 2;
  return 0;
}

function labelFor(state: string | null, sourcesFound?: number | null): string {
  if (state === "continuing") return "Finishing up…";
  if (state === "grounding" && typeof sourcesFound === "number") {
    return `Found ${sourcesFound} source${sourcesFound === 1 ? "" : "s"}`;
  }
  return STEPS[stepIndexFor(state)].label;
}

/**
 * Centered loading state for the canvas body while there's no text to show yet —
 * mirrors the empty-state icon badge from NewChatComposer so idle → generating →
 * ready reads as one continuous screen instead of a jump cut.
 */
export function CanvasStreamingHero({
  state,
  sourcesFound,
}: {
  state: string | null;
  sourcesFound?: number | null;
}) {
  const activeIndex = stepIndexFor(state);
  const ActiveIcon = STEPS[activeIndex].icon;
  const label = labelFor(state, sourcesFound);

  return (
    <div className="flex flex-col items-center gap-5 px-6 text-center">
      <div className="relative flex h-14 w-14 items-center justify-center rounded-2xl border border-brand/20 bg-brand-soft shadow-card">
        <span className="absolute inset-0 rounded-2xl bg-brand/15 animate-glow-pulse" />
        <AnimatePresence mode="wait">
          <motion.span
            key={activeIndex}
            initial={{ opacity: 0, scale: 0.7, rotate: -8 }}
            animate={{ opacity: 1, scale: 1, rotate: 0 }}
            exit={{ opacity: 0, scale: 0.7, rotate: 8 }}
            transition={{ duration: 0.22, ease }}
            className="relative"
          >
            <ActiveIcon className="h-6 w-6 text-brand" strokeWidth={1.75} />
          </motion.span>
        </AnimatePresence>
      </div>

      <div className="flex flex-col items-center gap-3">
        <AnimatePresence mode="wait">
          <motion.p
            key={label}
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.18 }}
            className={cn(
              "bg-clip-text text-[14px] font-medium text-transparent",
              "bg-[length:200%_100%] bg-gradient-to-r from-ink-muted via-ink to-ink-muted",
              "animate-text-shimmer",
            )}
          >
            {label}
          </motion.p>
        </AnimatePresence>

        <div className="flex items-center gap-1.5">
          {STEPS.map((step, i) => (
            <span
              key={step.key}
              className={cn(
                "h-1.5 rounded-full transition-all duration-300",
                i === activeIndex && "w-5 bg-brand animate-glow-pulse",
                i < activeIndex && "w-1.5 bg-brand/50",
                i > activeIndex && "w-1.5 bg-line",
              )}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
