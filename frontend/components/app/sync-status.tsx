import { cn } from "@/lib/utils";
import type { ProjectBinding } from "@/lib/api";

export type SyncTone = "ok" | "warn" | "bad" | "idle";

export function syncLabel(status: string | null | undefined): {
  label: string;
  tone: SyncTone;
  help: string;
} {
  const s = (status || "").toLowerCase();
  if (s === "ready" || s === "synced" || s === "idle" || s === "completed") {
    return {
      label: "Up to date",
      tone: "ok",
      help: "Synced and ready for chat & enhance.",
    };
  }
  if (s === "syncing" || s === "running" || s === "pending" || s === "queued") {
    return {
      label: "Syncing…",
      tone: "warn",
      help: "This can take a few minutes for large workspaces.",
    };
  }
  if (s === "failed" || s === "error") {
    return {
      label: "Needs attention",
      tone: "bad",
      help: "Last sync failed. Try Sync again, or Full re-sync if content looks incomplete.",
    };
  }
  return {
    label: status || "Not synced yet",
    tone: "idle",
    help: "Link a workspace, then press Sync to pull content into Prism.",
  };
}

export function StatusPill({
  tone,
  children,
}: {
  tone: SyncTone;
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium",
        tone === "ok" && "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
        tone === "warn" && "bg-amber-500/12 text-amber-800 dark:text-amber-200",
        tone === "bad" && "bg-red-500/12 text-red-700 dark:text-red-300",
        tone === "idle" && "bg-elevated text-ink-muted",
      )}
    >
      {children}
    </span>
  );
}

/** Human-readable line for an in-flight (or just-finished) sync's live progress. */
export function syncProgressText(
  binding: Pick<
    ProjectBinding,
    "sync_status" | "sync_stage" | "sync_progress_completed" | "sync_progress_total"
  >,
  noun: string,
): string | null {
  const status = (binding.sync_status || "").toLowerCase();
  if (!["syncing", "running", "pending", "queued"].includes(status)) return null;

  const completed = binding.sync_progress_completed;
  const total = binding.sync_progress_total;
  if (binding.sync_stage === "processing") {
    return total
      ? `Indexing ${completed?.toLocaleString()} of ${total.toLocaleString()} ${noun}…`
      : `Indexing ${noun}…`;
  }
  if (binding.sync_stage === "fetching") {
    return completed
      ? `Fetching ${noun}… ${completed.toLocaleString()} so far`
      : `Fetching ${noun}…`;
  }
  return `Starting sync…`;
}
