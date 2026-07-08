"use client";

import type { IndexStatus } from "@/lib/types/backend";

const STATUS_MAP: Record<
  string,
  { label: string; color: string; pulse?: boolean }
> = {
  pending: { label: "Pending", color: "text-white/40" },
  indexing_fast: { label: "Scanning files…", color: "text-yellow-300/80", pulse: true },
  indexing: { label: "Indexing…", color: "text-yellow-300/80", pulse: true },
  ready_fast: { label: "Fast indexed", color: "text-prism-cyan/80" },
  indexing_deep: { label: "Deep indexing…", color: "text-yellow-300/80", pulse: true },
  ready: { label: "Fully indexed", color: "text-emerald-400/90" },
  failed: { label: "Index failed", color: "text-red-400/80" },
};

export function isIndexingStatus(status: IndexStatus | string | null | undefined): boolean {
  if (!status) return false;
  return ["indexing_fast", "indexing", "indexing_deep"].includes(status);
}

export function IndexStatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return null;
  const info = STATUS_MAP[status] ?? { label: status, color: "text-white/40" };
  return (
    <span className={`inline-flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider ${info.color}`}>
      {info.pulse && (
        <span className="relative flex h-1.5 w-1.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-yellow-300/60 opacity-75" />
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-yellow-300/90" />
        </span>
      )}
      {info.label}
    </span>
  );
}

export function IndexProgressBar({ progress }: { progress: number }) {
  const pct = Math.round(Math.min(1, Math.max(0, progress)) * 100);
  return (
    <div className="mt-3 space-y-1">
      <div className="flex justify-between font-mono text-[10px] text-white/35">
        <span>Deep scan progress</span>
        <span>{pct}%</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
        <div
          className="h-full rounded-full bg-gradient-to-r from-prism-cyan/50 to-prism-cyan/80 transition-all duration-500"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export function IndexHelpText({
  status,
  fileCount,
  indexError,
}: {
  status: string | null | undefined;
  fileCount: number;
  indexError?: string | null;
}) {
  if (!status) return null;

  if (status === "failed" && indexError) {
    return (
      <p className="mt-2 rounded-lg border border-red-400/20 bg-red-400/[0.06] px-3 py-2 text-xs text-red-200/80">
        {indexError}
      </p>
    );
  }

  if (isIndexingStatus(status)) {
    return (
      <p className="mt-2 text-xs text-white/45">
        Prism Bridge is uploading and parsing your project in the background. Symbols,
        imports, and dependency graph update live — usually finishes in under a minute.
      </p>
    );
  }

  if ((status === "ready_fast" || status === "ready") && fileCount === 0) {
    return (
      <p className="mt-2 text-xs text-amber-300/70">
        Project synced, but no files were indexed yet. Open the project in Cursor or
        trigger a re-index.
      </p>
    );
  }

  return null;
}

export function LiveIndicator({ active }: { active: boolean }) {
  if (!active) return null;
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-prism-cyan/20 bg-prism-cyan/[0.06] px-2 py-0.5 font-mono text-[9px] uppercase tracking-wider text-prism-cyan/80">
      <span className="relative flex h-1.5 w-1.5">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-prism-cyan/60 opacity-75" />
        <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-prism-cyan" />
      </span>
      Live
    </span>
  );
}
