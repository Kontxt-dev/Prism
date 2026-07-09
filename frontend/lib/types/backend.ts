export interface ChangeBudget {
  max_files_to_edit: number;
  max_new_files: number;
  refactor_level: "none" | "light" | "full";
  must_follow_existing: boolean;
  architecture_changes: boolean;
}

export interface ScopePolicy {
  mode: "companion" | "indexed" | "greenfield";
  change_budget: ChangeBudget;
  architecture_changes: boolean;
  max_prompts: number;
  output_format: "cursor_scoped" | "full_execution";
}

export interface UserPreferences {
  user_id: string;
  output_style: string;
  expertise_level: string;
  preferred_model: string | null;
  domain_tags: string[];
  learned_domain_tags: string[];
  constraints: string | null;
  learned_constraints: string | null;
  default_mode: string;
  default_approval_mode: string;
  change_budget: ChangeBudget | null;
  auto_learn_preferences: boolean;
  change_budget_version: number;
  onboarding_completed_at: string | null;
  onboarding_skipped: boolean;
  active_preset: string | null;
  created_at: string;
  updated_at: string;
}

export interface PolicyPreview {
  preferences: UserPreferences;
  scope_policy: ScopePolicy;
  onboarding_completed: boolean;
  onboarding_skipped: boolean;
  active_preset: string | null;
  has_project_override: boolean;
}

export interface PreferencePreset {
  id: string;
  label: string;
  description: string;
}

export interface PreferenceAuditEntry {
  id: string;
  source: string;
  changed_fields: Record<string, unknown>;
  project_id: string | null;
  created_at: string;
}

export interface OnboardingPayload {
  task_type: "fix" | "feature" | "improve" | "greenfield";
  existing_code: "cursor" | "elsewhere" | "none";
  carefulness: "minimal" | "normal" | "refactor_ok";
  project_connection: "skip" | "bridge" | "manual";
}

export interface OnboardingResult {
  preferences: UserPreferences;
  scope_policy: ScopePolicy;
}

export type ConnectionStatus = "disconnected" | "pending" | "connected" | "error";
export type ConnectorCategory = "ai_assistant" | "dev_tool" | "observability";
export type ConnectorAvailability = "available" | "coming_soon";

export interface ConnectorInfo {
  slug: string;
  name: string;
  description: string;
  category: ConnectorCategory;
  availability: ConnectorAvailability;
  requires_bridge: boolean;
}

export interface ConnectionState {
  connector_slug: string;
  status: ConnectionStatus;
  device_name: string | null;
  last_seen_at: string | null;
  connected_at: string | null;
  error_message: string | null;
}

export interface ConnectorWithState {
  connector: ConnectorInfo;
  connection: ConnectionState | null;
}

export interface ConnectionList {
  connectors: ConnectorWithState[];
  connected_count: number;
}

export interface ConnectionDetail {
  connector: ConnectorInfo;
  connection: ConnectionState | null;
}

export interface ConnectStartResponse {
  connector_slug: string;
  status: ConnectionStatus;
  device_token: string;
  bridge_url: string;
  mcp_config_hint: Record<string, string>;
}

// ── Pairing flow ─────────────────────────────────────────────────────────────

export interface PairStartResponse {
  pairing_code: string;
  expires_in_seconds: number;
  connector_slug: string;
  api_url: string;
  local_pair_url: string;
  deep_link_url: string;
  download_url: string;
  bootstrap_sh_url: string;
  bootstrap_bat_url: string;
  bootstrap_command_url: string;
}

// ── Project registry ─────────────────────────────────────────────────────────

export type IndexStatus =
  | "pending"
  | "indexing_fast"
  | "indexing"
  | "ready_fast"
  | "indexing_deep"
  | "ready"
  | "failed";
export type ProjectSource = "manual" | "bridge";

export interface Project {
  id: string;
  name: string;
  root_path: string;
  host_root_path: string | null;
  source: ProjectSource;
  index_status: IndexStatus;
  index_error: string | null;
  file_count: number;
  last_synced_at: string | null;
  deep_scan_progress: number | null;
  created_at: string;
  updated_at: string;
}

export interface ActiveWorkspace {
  project_id: string | null;
  project_name: string | null;
  root_path: string | null;
  host_root_path: string | null;
  index_status: IndexStatus | null;
  file_count: number;
  index_error: string | null;
  deep_scan_progress: number | null;
  last_synced_at: string | null;
  connected: boolean;
  hot_context?: Record<string, unknown>;
  bridge_paired?: boolean | null;
  workspace_source?: string | null;
  workspace_live?: boolean;
  last_cursor_event_at?: string | null;
  last_cursor_hook?: string | null;
}

export interface ProjectList {
  projects: Project[];
  count: number;
}

export interface ProjectConnectRequest {
  name: string;
  root_path: string;
}

export interface ReindexResponse {
  project_id: string;
  index_status: IndexStatus;
  message: string;
}

export interface ProjectFile {
  id: string;
  path: string;
  language: string | null;
  summary: string | null;
  symbol_count: number | null;
  last_indexed_at: string | null;
}

export interface RelevantFilesRequest {
  task: string;
  limit?: number;
}

export interface ScoredFile {
  path: string;
  language: string | null;
  summary: string | null;
  score: number;
}

export interface ParsedIntent {
  goal: string;
  complexity: number;
  domain: string;
  task_type: string;
  missing_info: string[];
  sub_goals: string[];
  suggested_model: string | null;
  requires_codebase: boolean;
  clarifications: Record<string, string>;
}

export interface Task {
  id: string;
  user_id: string;
  project_id: string | null;
  session_id: string | null;
  raw_input: string;
  status: string;
  intent_json: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskDetail {
  id: string;
  user_id: string;
  project_id: string | null;
  session_id: string | null;
  raw_input: string;
  status: string;
  parsed_intent: ParsedIntent | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface PromptRun {
  id: string;
  task_id: string;
  user_id: string;
  status: string;
  approval_mode: string;
  scope_policy: ScopePolicy | null;
  graph_json: Record<string, unknown> | null;
  error_message: string | null;
  approved_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PromptNode {
  id: string;
  run_id: string;
  node_key: string;
  name: string | null;
  node_type: string | null;
  original_prompt: string | null;
  optimized_prompt: string | null;
  target_files: string[];
  model: string | null;
  result_text: string | null;
  quality_score: number | null;
  tokens_used: number | null;
  latency_ms: number | null;
  status: string;
  exec_order: number | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}
