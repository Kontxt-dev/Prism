import { authJson } from "@/lib/api-client";

export interface ChangeTarget {
  path: string;
  symbol_name: string | null;
  symbol_kind: string | null;
  line_start: number;
  line_end: number;
  change_type: string;
  instruction: string;
  rationale: string;
}

export interface ChangePlan {
  goal: string;
  approach: string;
  primary_targets: ChangeTarget[];
  secondary_targets: ChangeTarget[];
  read_only: ChangeTarget[];
  test_plan: string[];
  out_of_scope: string[];
  risks: string[];
  confidence: number;
  clarifying_questions: string[];
}

export interface SynthesizeRequest {
  task: string;
  task_type?: "fix" | "feature" | "refactor" | "explain";
  output_format?: "cursor" | "claude" | "generic";
}

export interface SynthesizeResponse {
  task_id: string;
  project_id: string;
  prompt: string;
  change_plan: ChangePlan;
  confidence: number;
  clarifying_questions: string[];
  tokens_estimated: number;
  targets_count: number;
}

export async function synthesizePrompt(
  projectId: string,
  body: SynthesizeRequest,
): Promise<SynthesizeResponse> {
  return authJson<SynthesizeResponse>(`/api/v1/registry/projects/${projectId}/synthesize`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}
