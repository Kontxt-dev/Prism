import type { ScopePolicy } from "@/lib/types/backend";
import { formatLabel, SCOPE_MODE_LABELS } from "@/lib/labels";

export function ScopePolicyCard({ policy }: { policy: ScopePolicy }) {
  return (
    <div className="glass-strong rounded-2xl p-6">
      <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Scope policy</p>
      <p className="mt-3 font-display text-xl font-semibold text-white">
        {formatLabel(SCOPE_MODE_LABELS, policy.mode)}
      </p>
      <div className="mt-5 grid gap-3 sm:grid-cols-2">
        <Metric label="Max files to edit" value={String(policy.change_budget.max_files_to_edit)} />
        <Metric label="Max new files" value={String(policy.change_budget.max_new_files)} />
        <Metric label="Refactor level" value={policy.change_budget.refactor_level} />
        <Metric label="Architecture changes" value={policy.change_budget.architecture_changes ? "Allowed" : "Locked"} />
        <Metric label="Max prompts" value={String(policy.max_prompts)} />
        <Metric label="Output" value={policy.output_format.replace(/_/g, " ")} />
      </div>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-3">
      <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">{label}</p>
      <p className="mt-1 text-sm font-medium capitalize text-white/80">{value}</p>
    </div>
  );
}
