"use client";

import { cn } from "@/lib/utils";

export function OptionTile({
  selected,
  title,
  description,
  onClick,
}: {
  selected: boolean;
  title: string;
  description: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "w-full rounded-xl border p-4 text-left transition-all duration-300",
        selected
          ? "border-prism-cyan/40 bg-prism-cyan/[0.08] shadow-[0_0_24px_rgba(34,211,238,0.08)]"
          : "border-white/[0.08] bg-white/[0.02] hover:border-white/[0.14] hover:bg-white/[0.04]",
      )}
    >
      <p className="font-display text-sm font-semibold text-white">{title}</p>
      <p className="mt-1.5 text-xs leading-relaxed text-white/45">{description}</p>
    </button>
  );
}

export function StepProgress({ steps, current }: { steps: string[]; current: number }) {
  return (
    <div className="mb-8 flex gap-2">
      {steps.map((step, i) => (
        <div key={step} className="flex-1">
          <div
            className={cn(
              "h-1 rounded-full transition-colors",
              i <= current ? "bg-prism-cyan/70" : "bg-white/10",
            )}
          />
          <p
            className={cn(
              "mt-2 hidden font-mono text-[9px] uppercase tracking-wider sm:block",
              i === current ? "text-prism-cyan/80" : "text-white/25",
            )}
          >
            {step}
          </p>
        </div>
      ))}
    </div>
  );
}
