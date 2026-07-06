import { cn } from "@/lib/utils";
import { formatLabel, RUN_STATUS_LABELS, TASK_STATUS_LABELS } from "@/lib/labels";

const toneMap: Record<string, string> = {
  created: "bg-white/10 text-white/60",
  pending: "bg-white/10 text-white/60",
  parsing: "bg-prism-cyan/15 text-prism-cyan",
  clarifying: "bg-amber-400/15 text-amber-200",
  scoping: "bg-prism-violet/15 text-prism-violet",
  planning: "bg-prism-violet/15 text-prism-violet",
  optimizing: "bg-prism-blue/15 text-prism-blue",
  awaiting_approval: "bg-amber-400/15 text-amber-200",
  executing: "bg-prism-cyan/15 text-prism-cyan",
  completed: "bg-emerald-400/15 text-emerald-200",
  failed: "bg-red-400/15 text-red-200",
  cancelled: "bg-white/10 text-white/40",
  approved: "bg-emerald-400/15 text-emerald-200",
  running: "bg-prism-cyan/15 text-prism-cyan",
  skipped: "bg-white/10 text-white/40",
};

export function StatusBadge({
  status,
  kind = "task",
  className,
}: {
  status: string;
  kind?: "task" | "run" | "node";
  className?: string;
}) {
  const labels = kind === "run" || kind === "node" ? RUN_STATUS_LABELS : TASK_STATUS_LABELS;
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider",
        toneMap[status] ?? "bg-white/10 text-white/50",
        className,
      )}
    >
      {formatLabel(labels, status)}
    </span>
  );
}
