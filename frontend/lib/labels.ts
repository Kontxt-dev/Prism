export const SCOPE_MODE_LABELS: Record<string, string> = {
  companion: "Companion",
  indexed: "Indexed",
  greenfield: "Greenfield",
};

export const APPROVAL_MODE_LABELS: Record<string, string> = {
  auto: "Auto",
  step: "Step-by-step",
  full: "Full review",
};

export const OUTPUT_STYLE_LABELS: Record<string, string> = {
  concise: "Concise",
  balanced: "Balanced",
  detailed: "Detailed",
  "step-by-step": "Step-by-step",
};

export const EXPERTISE_LABELS: Record<string, string> = {
  beginner: "Beginner",
  intermediate: "Intermediate",
  senior: "Senior",
};

export const TASK_STATUS_LABELS: Record<string, string> = {
  created: "Created",
  parsing: "Parsing intent",
  clarifying: "Needs clarification",
  scoping: "Scoping",
  planning: "Planning",
  optimizing: "Optimizing",
  awaiting_approval: "Awaiting approval",
  executing: "Executing",
  completed: "Completed",
  failed: "Failed",
};

export const RUN_STATUS_LABELS: Record<string, string> = {
  pending: "Pending",
  awaiting_approval: "Awaiting approval",
  approved: "Approved",
  executing: "Executing",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

export const NODE_TYPE_LABELS: Record<string, string> = {
  inspect: "Inspect",
  implement: "Implement",
  verify: "Verify",
};

export function formatLabel(map: Record<string, string>, value: string): string {
  return map[value] ?? value.replace(/_/g, " ");
}
