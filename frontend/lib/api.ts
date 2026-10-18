import { apiUrl, getApiBaseUrl, withApiHeaders } from "@/lib/api-request";

export { getApiBaseUrl };

export function formatApiError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof TypeError) {
    const detail = (err.message || "").trim();
    // Browsers throw TypeError on network failures ("Failed to fetch"), but also
    // for unrelated bugs. Keep the compose hint only when it looks like connectivity.
    if (/failed to fetch|networkerror|load failed|fetch failed/i.test(detail)) {
      return (
        `Cannot reach the API at ${getApiBaseUrl()} (${detail}). ` +
        `If docker compose is already up, hard-refresh and retry; otherwise start it with: docker compose up backend`
      );
    }
    return detail ? `${fallback}: ${detail}` : fallback;
  }
  return fallback;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
    public correlationId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
}

export interface User {
  id: string;
  email: string;
  full_name?: string | null;
  first_name?: string | null;
  last_name?: string | null;
  company?: string | null;
  job_title?: string | null;
  is_active: boolean;
  created_at: string;
  terms_accepted_at?: string | null;
  terms_version?: string | null;
  must_change_password?: boolean;
  team?: {
    id: string;
    name: string;
    role: "owner" | "admin" | "member" | "viewer";
  } | null;
}

export interface RegisterPayload {
  email: string;
  password: string;
  full_name: string;
  company?: string;
  job_title?: string;
  terms_accepted: boolean;
  terms_version: string;
}

export interface AuthResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  refresh_expires_at: string;
  user: User;
}

export interface SessionInfoResponse {
  session_id: string;
  expires_in: number;
  refresh_expires_at: string;
}

interface ApiErrorBody {
  error?: string;
  message?: string;
  correlation_id?: string;
}

async function parseResponse<T>(res: Response): Promise<T> {
  const body = (await res.json().catch(() => ({}))) as T & ApiErrorBody;

  if (!res.ok) {
    throw new ApiError(
      body.message ?? `Request failed (${res.status})`,
      res.status,
      body.error ?? "unknown_error",
      body.correlation_id,
    );
  }

  return body as T;
}

function authHeaders(token?: string): Headers {
  const headers = withApiHeaders({ "Content-Type": "application/json" });
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return headers;
}

export async function checkHealth(): Promise<HealthResponse> {
  const res = await fetch(apiUrl("/api/v1/health"), {
    cache: "no-store",
    headers: withApiHeaders(),
  });
  return parseResponse<HealthResponse>(res);
}

export async function registerAccount(payload: RegisterPayload): Promise<AuthResponse> {
  const res = await fetch(apiUrl("/api/v1/auth/register"), {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify(payload),
  });
  return parseResponse<AuthResponse>(res);
}

export async function loginAccount(email: string, password: string): Promise<AuthResponse> {
  const res = await fetch(apiUrl("/api/v1/auth/login"), {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ email, password }),
  });
  return parseResponse<AuthResponse>(res);
}

export async function refreshSession(refreshToken: string): Promise<AuthResponse> {
  const res = await fetch(apiUrl("/api/v1/auth/refresh"), {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  return parseResponse<AuthResponse>(res);
}

export async function logoutSession(accessToken: string, refreshToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/auth/logout"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ refresh_token: refreshToken }),
  });

  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function getCurrentUser(accessToken: string): Promise<User> {
  const res = await fetch(apiUrl("/api/v1/users/me"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<User>(res);
}

export type TeamRole = "owner" | "admin" | "member" | "viewer";

export interface TeamMember extends User {
  role: TeamRole;
}

export interface Team {
  id: string;
  name: string;
  role: TeamRole;
  members: TeamMember[];
}

export async function createTeam(accessToken: string, name: string): Promise<Team> {
  const res = await fetch(apiUrl("/api/v1/teams"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ name }),
  });
  return parseResponse<Team>(res);
}

export async function getMyTeam(accessToken: string): Promise<Team> {
  const res = await fetch(apiUrl("/api/v1/teams/me"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<Team>(res);
}

export async function addTeamMember(
  accessToken: string,
  teamId: string,
  payload: {
    first_name: string;
    last_name: string;
    email: string;
    password: string;
    role: Exclude<TeamRole, "owner">;
  },
): Promise<User> {
  const res = await fetch(apiUrl(`/api/v1/teams/${teamId}/members`), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<User>(res);
}

export async function updateMemberRole(
  accessToken: string,
  teamId: string,
  userId: string,
  role: TeamRole,
): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/teams/${teamId}/members/${userId}`), {
    method: "PATCH",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ role }),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function removeMember(
  accessToken: string,
  teamId: string,
  userId: string,
): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/teams/${teamId}/members/${userId}`), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function changePassword(
  accessToken: string,
  currentPassword: string,
  newPassword: string,
): Promise<AuthResponse> {
  const res = await fetch(apiUrl("/api/v1/auth/change-password"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify({
      current_password: currentPassword,
      new_password: newPassword,
    }),
  });
  return parseResponse<AuthResponse>(res);
}

export interface OverlayStatus {
  overlay_project_id?: string | null;
  parent_project_id?: string | null;
  status: string;
  ahead_count: number;
  last_synced_at?: string | null;
  enrichment_total?: number | null;
  enrichment_completed?: number | null;
  file_count?: number | null;
  index_status?: string | null;
}

export async function getOverlayStatus(
  accessToken: string,
  parentProjectId: string,
): Promise<OverlayStatus | null> {
  const res = await fetch(apiUrl(`/api/v1/registry/projects/${parentProjectId}/overlay/status`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  if (res.status === 404) return null;
  const data = await parseResponse<OverlayStatus>(res);
  if (data.status === "none") return null;
  return data;
}

export const getMyOverlayStatus = getOverlayStatus;

export interface Project {
  id: string;
  name: string;
  root_path: string;
  host_root_path?: string | null;
  device_id?: string | null;
  source: string;
  index_mode?: string;
  github_repo_full_name?: string | null;
  github_default_branch?: string | null;
  remote_head_sha?: string | null;
  local_ahead_count?: number;
  index_status: string;
  index_error?: string | null;
  merkle_root?: string | null;
  index_generation: number;
  file_count: number;
  symbol_count: number;
  enrichment_total?: number;
  enrichment_completed?: number;
  enrichment_stage?: string | null;
  enrichment_heartbeat_at?: string | null;
  enrichment_offset?: number;
  semantic_lag?: number;
  index_cancelled_at?: string | null;
  index_cancel_reason?: string | null;
  last_synced_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectStatus {
  project_id: string;
  index_status: string;
  merkle_root?: string | null;
  index_generation: number;
  file_count: number;
  symbol_count: number;
  enrichment_total?: number;
  enrichment_completed?: number;
  enrichment_stage?: string | null;
  enrichment_heartbeat_at?: string | null;
  enrichment_offset?: number;
  semantic_lag?: number;
  index_cancelled_at?: string | null;
  index_cancel_reason?: string | null;
  last_synced_at?: string | null;
}

export interface AgentDevice {
  id: string;
  name: string;
  token_prefix: string;
  device_token?: string | null;
  created_at: string;
}

export interface SearchHit {
  symbol_id: string;
  qualified_name: string;
  file_path: string;
  start_line: number;
  end_line: number;
  signature?: string | null;
  summary?: string | null;
  score?: number | null;
  source: string;
}

export interface AgentDeviceDetail {
  id: string;
  name: string;
  token_prefix: string;
  hostname?: string | null;
  agent_version?: string | null;
  system_json?: Record<string, unknown> | null;
  repos_json?: DiscoveredRepo[] | null;
  is_online: boolean;
  last_seen_at?: string | null;
  created_at: string;
}

export interface DiscoveredRepo {
  path: string;
  name: string;
  remote_url?: string | null;
  branch?: string | null;
}

export interface PairingCode {
  code: string;
  expires_at: string;
}

export async function createPairingCode(accessToken: string): Promise<PairingCode> {
  const res = await fetch(apiUrl("/api/v1/agent/pairing-code"), {
    method: "POST",
    headers: authHeaders(accessToken),
  });
  return parseResponse<PairingCode>(res);
}

export async function listAgentDevices(accessToken: string): Promise<AgentDeviceDetail[]> {
  const res = await fetch(apiUrl("/api/v1/agent/devices"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<AgentDeviceDetail[]>(res);
}

export async function connectProjectFromDevice(
  accessToken: string,
  payload: { device_id: string; name: string; host_root_path: string; remote_url?: string | null },
): Promise<Project> {
  const res = await fetch(apiUrl("/api/v1/registry/projects/from-device"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<Project>(res);
}

export async function revokeAgentDevice(accessToken: string, deviceId: string): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/agent/devices/${deviceId}`), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export interface ExtensionDeviceDetail {
  id: string;
  name: string;
  provider: string;
  token_prefix: string;
  browser?: string | null;
  extension_version?: string | null;
  is_online: boolean;
  last_seen_at?: string | null;
  created_at: string;
}

export async function listExtensionDevices(accessToken: string): Promise<ExtensionDeviceDetail[]> {
  const res = await fetch(apiUrl("/api/v1/extension/devices"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ExtensionDeviceDetail[]>(res);
}

export async function revokeExtensionDevice(accessToken: string, deviceId: string): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/extension/devices/${deviceId}`), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function deleteProject(accessToken: string, projectId: string): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/registry/projects/${projectId}`), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function listProjects(accessToken: string): Promise<Project[]> {
  const res = await fetch(apiUrl("/api/v1/registry/projects"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<Project[]>(res);
}

export async function connectProject(
  accessToken: string,
  payload: { name: string; root_path: string; host_root_path?: string },
): Promise<Project> {
  const res = await fetch(apiUrl("/api/v1/registry/projects"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<Project>(res);
}

export async function getProjectStatus(
  accessToken: string,
  projectId: string,
): Promise<ProjectStatus> {
  const res = await fetch(apiUrl(`/api/v1/registry/projects/${projectId}/status`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ProjectStatus>(res);
}

export async function reindexProject(accessToken: string, projectId: string): Promise<Project> {
  const res = await fetch(apiUrl(`/api/v1/registry/projects/${projectId}/reindex`), {
    method: "POST",
    headers: authHeaders(accessToken),
  });
  return parseResponse<Project>(res);
}

export async function cancelProjectIndex(accessToken: string, projectId: string): Promise<Project> {
  const res = await fetch(apiUrl(`/api/v1/registry/projects/${projectId}/cancel`), {
    method: "POST",
    headers: authHeaders(accessToken),
  });
  return parseResponse<Project>(res);
}

export async function pairAgent(
  accessToken: string,
  payload: { name?: string; host_info?: string } = {},
): Promise<AgentDevice> {
  const res = await fetch(apiUrl("/api/v1/agent/pair"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<AgentDevice>(res);
}

export async function searchSymbols(
  accessToken: string,
  projectId: string,
  query: string,
  mode: "lexical" | "semantic" | "hybrid" = "hybrid",
): Promise<{ query: string; mode: string; hits: SearchHit[] }> {
  const params = new URLSearchParams({ q: query, mode });
  const res = await fetch(
    apiUrl(`/api/v1/intelligence/projects/${projectId}/search?${params}`),
    {
      headers: authHeaders(accessToken),
      cache: "no-store",
    },
  );
  return parseResponse(res);
}

export interface GodNode {
  symbol_id: string;
  qualified_name: string;
  file_path?: string | null;
  kind?: string | null;
  edge_count: number;
  community_id?: number | null;
}

export interface SurprisingConnection {
  from_symbol_id: string;
  to_symbol_id: string;
  from_name: string;
  to_name: string;
  from_file?: string | null;
  to_file?: string | null;
  edge_type?: string | null;
  confidence_label?: string | null;
  why?: string | null;
}

export interface SuggestedQuestion {
  type: string;
  question?: string | null;
  why?: string | null;
}

export interface CommunitySummary {
  community_id: number;
  label: string;
  symbol_count: number;
  top_symbols: string[];
}

export interface GraphInsights {
  god_nodes: GodNode[];
  surprising_connections: SurprisingConnection[];
  suggested_questions: SuggestedQuestion[];
  communities: CommunitySummary[];
  graph_diff?: {
    summary: string;
    new_symbols: { symbol_id: string; qualified_name: string }[];
    removed_symbols: { symbol_id: string; qualified_name: string }[];
  } | null;
  updated_at?: string | null;
}

export async function getProjectInsights(
  accessToken: string,
  projectId: string,
): Promise<GraphInsights> {
  const res = await fetch(apiUrl(`/api/v1/intelligence/projects/${projectId}/insights`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<GraphInsights>(res);
}

export async function getSessionInfo(accessToken: string): Promise<SessionInfoResponse> {
  const res = await fetch(apiUrl("/api/v1/auth/session"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<SessionInfoResponse>(res);
}

export interface ConnectorStatus {
  provider: string;
  configured: boolean;
  connected: boolean;
  login?: string | null;
  scopes?: string | null;
  mode?: string | null;
  webhook_configured?: boolean | null;
  instance_url?: string | null;
}

export interface ApiKeyIssueResponse {
  user_id: string;
  api_key: string;
  api_key_prefix: string;
  message: string;
}

export interface GitHubRepo {
  id: number;
  full_name: string;
  name: string;
  owner: string;
  private: boolean;
  default_branch: string;
  html_url?: string | null;
  clone_url?: string | null;
  updated_at?: string | null;
}

export async function listConnectors(accessToken: string): Promise<ConnectorStatus[]> {
  const res = await fetch(apiUrl("/api/v1/connectors"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ConnectorStatus[]>(res);
}

export async function getGitHubAuthorizeUrl(accessToken: string): Promise<string> {
  const res = await fetch(apiUrl("/api/v1/connectors/github/authorize"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  const body = await parseResponse<{ authorize_url: string }>(res);
  return body.authorize_url;
}

export async function issueApiKey(
  accessToken: string,
  userId: string,
): Promise<ApiKeyIssueResponse> {
  const res = await fetch(apiUrl(`/api/v1/users/${userId}/api-key`), {
    method: "POST",
    headers: authHeaders(accessToken),
  });
  return parseResponse<ApiKeyIssueResponse>(res);
}

export async function disconnectGitHub(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/github"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function listGitHubRepos(
  accessToken: string,
  opts?: { page?: number; per_page?: number },
): Promise<GitHubRepo[]> {
  const page = opts?.page ?? 1;
  const per_page = opts?.per_page ?? 100;
  const res = await fetch(
    apiUrl(`/api/v1/connectors/github/repos?page=${page}&per_page=${per_page}`),
    {
      headers: authHeaders(accessToken),
      cache: "no-store",
    },
  );
  return parseResponse<GitHubRepo[]>(res);
}

export async function connectGitHubProject(
  accessToken: string,
  payload: { repo_full_name: string; branch?: string; name?: string; device_id?: string },
): Promise<Project> {
  const res = await fetch(apiUrl("/api/v1/connectors/github/projects"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<Project>(res);
}

export interface JiraSite {
  id: string;
  name?: string | null;
  url?: string | null;
}

export interface JiraProject {
  id?: string | null;
  key: string;
  name?: string | null;
  project_type?: string | null;
}

export interface NotionWorkspace {
  id?: string | null;
  name?: string | null;
  url?: string | null;
}

export interface NotionPage {
  id?: string | null;
  title?: string | null;
  url?: string | null;
  last_edited_time?: string | null;
}

export interface NotionDatabase {
  id: string;
  title?: string | null;
  url?: string | null;
}

export interface ProjectBinding {
  id: string;
  project_id: string;
  provider: string;
  external_workspace_id: string;
  external_resource_id: string;
  external_meta_json?: Record<string, unknown> | null;
  sync_status: string;
  sync_stage?: "fetching" | "processing" | null;
  sync_progress_completed?: number | null;
  sync_progress_total?: number | null;
  entity_count: number;
  last_synced_at?: string | null;
  last_error?: string | null;
  is_active: boolean;
}

export interface WorkEntitySummary {
  id: string;
  external_id: string;
  title?: string | null;
  status?: string | null;
  entity_type: string;
  external_url?: string | null;
}

export interface WorkItemListResponse {
  items: WorkEntitySummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ContextSnapshot {
  project_id: string;
  work_key: string;
  work_context: Record<string, unknown>;
  inferred_context: Array<Record<string, unknown>>;
  code_targets: Array<Record<string, unknown>>;
  related_tests: Array<Record<string, unknown>>;
  gaps: string[];
  contradictions?: string[];
  context_incomplete: boolean;
  overall_confidence: number;
  pending_relations?: Array<{
    id: string;
    to_target_type: string;
    to_target_id: string;
    relation_type: string;
    confidence: number;
    source: string;
    evidence?: Record<string, unknown>;
  }>;
  timeline?: Array<{
    event_type: string;
    occurred_at?: string | null;
    payload?: Record<string, unknown>;
  }>;
}

export async function getJiraAuthorizeUrl(accessToken: string): Promise<string> {
  const res = await fetch(apiUrl("/api/v1/connectors/jira/authorize"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  const body = await parseResponse<{ authorize_url: string }>(res);
  return body.authorize_url;
}

export async function disconnectJira(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/jira"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function listJiraSites(accessToken: string): Promise<JiraSite[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/jira/sites"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<JiraSite[]>(res);
}

export async function listJiraProjects(
  accessToken: string,
  cloudId: string,
): Promise<JiraProject[]> {
  const res = await fetch(
    apiUrl(`/api/v1/connectors/jira/projects?cloud_id=${encodeURIComponent(cloudId)}`),
    {
      headers: authHeaders(accessToken),
      cache: "no-store",
    },
  );
  return parseResponse<JiraProject[]>(res);
}

export async function getNotionAuthorizeUrl(accessToken: string): Promise<string> {
  const res = await fetch(apiUrl("/api/v1/connectors/notion/authorize"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  const body = await parseResponse<{ authorize_url: string }>(res);
  return body.authorize_url;
}

export async function disconnectNotion(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/notion"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function getLinearAuthorizeUrl(accessToken: string): Promise<string> {
  const res = await fetch(apiUrl("/api/v1/connectors/linear/authorize"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  const body = await parseResponse<{ authorize_url: string }>(res);
  return body.authorize_url;
}

export async function disconnectLinear(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/linear"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function listNotionWorkspaces(accessToken: string): Promise<NotionWorkspace[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/notion/workspaces"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<NotionWorkspace[]>(res);
}

export async function listNotionPages(accessToken: string): Promise<NotionPage[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/notion/pages"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<NotionPage[]>(res);
}

export async function listNotionDatabases(accessToken: string): Promise<NotionDatabase[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/notion/databases"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<NotionDatabase[]>(res);
}

export interface ElasticsearchIndex {
  name: string;
  docs: number;
  store_size?: string | null;
  health?: string | null;
  timestamp_field?: string | null;
}

export interface ElasticsearchConnectResult {
  provider: string;
  connected: boolean;
  login?: string | null;
  cluster_identity?: string | null;
}

export async function testElasticsearch(
  accessToken: string,
  payload: { url: string; api_key: string; verify_tls?: boolean },
): Promise<{ ok: boolean; cluster_name?: string | null; version?: string | null }> {
  const res = await fetch(apiUrl("/api/v1/connectors/elasticsearch/test"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse(res);
}

export async function connectElasticsearch(
  accessToken: string,
  payload: { url: string; api_key: string; verify_tls?: boolean },
): Promise<ElasticsearchConnectResult> {
  const res = await fetch(apiUrl("/api/v1/connectors/elasticsearch"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<ElasticsearchConnectResult>(res);
}

export async function disconnectElasticsearch(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/elasticsearch"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function listElasticsearchIndices(
  accessToken: string,
): Promise<ElasticsearchIndex[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/elasticsearch/indices"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ElasticsearchIndex[]>(res);
}

export interface SplunkIndex {
  name: string;
  docs: number;
  datatype?: string | null;
  timestamp_field?: string | null;
}

export interface SplunkConnectResult {
  provider: string;
  connected: boolean;
  login?: string | null;
  instance_identity?: string | null;
}

export async function testSplunk(
  accessToken: string,
  payload: { url: string; token: string; verify_tls?: boolean },
): Promise<{ ok: boolean; server_name?: string | null; version?: string | null }> {
  const res = await fetch(apiUrl("/api/v1/connectors/splunk/test"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse(res);
}

export async function connectSplunk(
  accessToken: string,
  payload: { url: string; token: string; verify_tls?: boolean },
): Promise<SplunkConnectResult> {
  const res = await fetch(apiUrl("/api/v1/connectors/splunk"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<SplunkConnectResult>(res);
}

export async function disconnectSplunk(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/splunk"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export interface GrafanaDatasource {
  uid: string;
  name: string;
  type: string;
  is_default?: boolean;
  url?: string | null;
}

export interface GrafanaDashboard {
  uid: string;
  title: string;
  url?: string | null;
  folder_title?: string | null;
  tags?: string[];
}

export interface GrafanaConnectResult {
  provider?: string;
  connected: boolean;
  login?: string | null;
  instance_identity?: string | null;
  mode?: string | null;
}

export async function testGrafana(
  accessToken: string,
  payload: { url: string; api_token: string; verify_tls?: boolean },
): Promise<{ ok: boolean; org_name?: string | null; version?: string | null }> {
  const res = await fetch(apiUrl("/api/v1/connectors/grafana/test"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse(res);
}

export async function connectGrafana(
  accessToken: string,
  payload?: {
    url?: string;
    api_token?: string;
    verify_tls?: boolean;
    webhook_only?: boolean;
  },
): Promise<GrafanaConnectResult> {
  const res = await fetch(apiUrl("/api/v1/connectors/grafana"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload ?? { webhook_only: true }),
  });
  return parseResponse<GrafanaConnectResult>(res);
}

export async function disconnectGrafana(accessToken: string): Promise<void> {
  const res = await fetch(apiUrl("/api/v1/connectors/grafana"), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function listGrafanaDatasources(accessToken: string): Promise<GrafanaDatasource[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/grafana/datasources"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<GrafanaDatasource[]>(res);
}

export async function listGrafanaDashboards(accessToken: string): Promise<GrafanaDashboard[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/grafana/dashboards"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<GrafanaDashboard[]>(res);
}

export async function listSplunkIndexes(accessToken: string): Promise<SplunkIndex[]> {
  const res = await fetch(apiUrl("/api/v1/connectors/splunk/indexes"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<SplunkIndex[]>(res);
}

export async function listProjectBindings(
  accessToken: string,
  projectId: string,
): Promise<ProjectBinding[]> {
  const res = await fetch(apiUrl(`/api/v1/projects/${projectId}/bindings`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ProjectBinding[]>(res);
}

export async function createProjectBinding(
  accessToken: string,
  projectId: string,
  payload: {
    provider?: string;
    external_workspace_id: string;
    external_resource_id: string;
    site_url?: string;
    site_name?: string;
    external_meta?: Record<string, unknown>;
    notion_work_databases?: string[];
    field_map?: Record<string, string>;
    kibana_url?: string;
    min_level?: string;
    sourcetype?: string;
    /** service → { index, env?, sourcetype? } for log routing */
    service_map?: Record<
      string,
      {
        index?: string;
        env?: string;
        sourcetype?: string;
        /** Repo path prefixes for stack-less code seeding */
        default_paths?: string[];
        paths?: string[];
        code_paths?: string[];
        /** HTTP route → repo path */
        route_map?: Record<string, string>;
      }
    >;
    /** Used when the user asks vaguely (no service named) */
    default_service?: string;
    default_time_gte?: string;
  },
): Promise<ProjectBinding> {
  const res = await fetch(apiUrl(`/api/v1/projects/${projectId}/bindings`), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(payload),
  });
  return parseResponse<ProjectBinding>(res);
}

export async function updateBindingServiceMap(
  accessToken: string,
  projectId: string,
  bindingId: string,
  serviceMap: Record<
    string,
    {
      index?: string;
      env?: string;
      sourcetype?: string;
      default_paths?: string[];
      route_map?: Record<string, string>;
    }
  >,
): Promise<ProjectBinding> {
  const res = await fetch(
    apiUrl(`/api/v1/projects/${projectId}/bindings/${bindingId}/service-map`),
    {
      method: "PATCH",
      headers: authHeaders(accessToken),
      body: JSON.stringify({ service_map: serviceMap }),
    },
  );
  return parseResponse<ProjectBinding>(res);
}

export async function triggerBindingSync(
  accessToken: string,
  projectId: string,
  bindingId: string,
  cold = false,
): Promise<{ job_id: string; status: string }> {
  const res = await fetch(
    apiUrl(`/api/v1/projects/${projectId}/bindings/${bindingId}/sync?cold=${cold}`),
    {
      method: "POST",
      headers: authHeaders(accessToken),
    },
  );
  return parseResponse<{ job_id: string; status: string }>(res);
}

// ── Gemini usage & cost ─────────────────────────────────────────────
// Vertex Gemini only: embedding / rerank spend is not metered here.

export interface UsageTotals {
  requests: number;
  errors: number;
  prompt_tokens: number;
  cached_prompt_tokens: number;
  billable_input_tokens: number;
  output_tokens: number;
  thoughts_tokens: number;
  tool_prompt_tokens: number;
  total_tokens: number;
  cost_usd: number;
  avg_cost_usd: number;
  avg_latency_ms: number;
  cache_hit_ratio: number;
}

export interface UsageBreakdownRow extends UsageTotals {
  key: string;
}

export interface UsageDayRow extends UsageTotals {
  day: string;
}

export interface UsageStackPoint {
  day: string;
  operation: string;
  cost_usd: number;
  total_tokens: number;
}

export interface UsageSummary {
  start: string;
  end: string;
  provider: string;
  priced: boolean;
  pricing_version: string;
  totals: UsageTotals;
  by_operation: UsageBreakdownRow[];
  by_model: UsageBreakdownRow[];
  by_project: UsageBreakdownRow[];
}

export interface UsageSeries {
  start: string;
  end: string;
  series: UsageDayRow[];
  stacked: UsageStackPoint[];
}

/** Claude Code CLI usage: tokens + model only, never cost — Claude Code
 * hooks don't expose pricing, only token counts read from the transcript. */
export interface ClaudeCodeUsageTotals {
  input_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
  output_tokens: number;
  total_tokens: number;
  message_count: number;
}

export interface ClaudeCodeUsageBreakdownRow extends ClaudeCodeUsageTotals {
  key: string;
}

export interface ClaudeCodeUsageDayRow extends ClaudeCodeUsageTotals {
  day: string;
}

export interface ClaudeCodeUsageSummary {
  start: string;
  end: string;
  totals: ClaudeCodeUsageTotals;
  by_model: ClaudeCodeUsageBreakdownRow[];
}

export interface ClaudeCodeUsageSeries {
  start: string;
  end: string;
  series: ClaudeCodeUsageDayRow[];
}

export interface UsageEvent {
  id: string;
  created_at: string;
  operation: string;
  pool: string;
  model: string;
  model_version: string | null;
  traffic_type: string | null;
  call_kind: string;
  attempt: number;
  status: string;
  finish_reason: string | null;
  prompt_tokens: number;
  cached_prompt_tokens: number;
  output_tokens: number;
  thoughts_tokens: number;
  tool_prompt_tokens: number;
  total_tokens: number;
  cost_usd: number | null;
  latency_ms: number | null;
  ttft_ms: number | null;
  usage_source: string;
  billing_actor: string;
  project_id: string | null;
  conversation_id: string | null;
  error_code: string | null;
}

export interface UsageEventsPage {
  events: UsageEvent[];
  next_before: string | null;
}

export interface TeamUsageMemberRow extends UsageTotals {
  user_id: string;
  email: string | null;
  full_name: string | null;
}

export interface TeamUsage {
  start: string;
  end: string;
  team_id: string;
  team_name: string;
  totals: UsageTotals;
  members: TeamUsageMemberRow[];
  by_operation: UsageBreakdownRow[];
}

export interface UsageRange {
  from?: string;
  to?: string;
  projectId?: string;
}

function usageQuery(range: UsageRange, extra?: Record<string, string | number | undefined>): string {
  const params = new URLSearchParams();
  if (range.from) params.set("from", range.from);
  if (range.to) params.set("to", range.to);
  if (range.projectId) params.set("project_id", range.projectId);
  for (const [key, value] of Object.entries(extra ?? {})) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const query = params.toString();
  return query ? `?${query}` : "";
}

export async function getUsageSummary(
  accessToken: string,
  range: UsageRange = {},
): Promise<UsageSummary> {
  const res = await fetch(apiUrl(`/api/v1/usage/me/summary${usageQuery(range)}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<UsageSummary>(res);
}

export async function getUsageSeries(
  accessToken: string,
  range: UsageRange = {},
): Promise<UsageSeries> {
  const res = await fetch(apiUrl(`/api/v1/usage/me/series${usageQuery(range)}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<UsageSeries>(res);
}

export async function getUsageEvents(
  accessToken: string,
  range: UsageRange = {},
  options: { operation?: string; limit?: number; before?: string } = {},
): Promise<UsageEventsPage> {
  const query = usageQuery(range, {
    operation: options.operation,
    limit: options.limit ?? 50,
    before: options.before,
  });
  const res = await fetch(apiUrl(`/api/v1/usage/me/events${query}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<UsageEventsPage>(res);
}

export async function getTeamUsage(
  accessToken: string,
  range: UsageRange = {},
): Promise<TeamUsage> {
  const res = await fetch(apiUrl(`/api/v1/usage/team/summary${usageQuery(range)}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<TeamUsage>(res);
}

export async function getClaudeCodeUsageSummary(
  accessToken: string,
  range: UsageRange = {},
): Promise<ClaudeCodeUsageSummary> {
  const res = await fetch(apiUrl(`/api/v1/usage/claude-code/summary${usageQuery(range)}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ClaudeCodeUsageSummary>(res);
}

export async function getClaudeCodeUsageSeries(
  accessToken: string,
  range: UsageRange = {},
): Promise<ClaudeCodeUsageSeries> {
  const res = await fetch(apiUrl(`/api/v1/usage/claude-code/series${usageQuery(range)}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ClaudeCodeUsageSeries>(res);
}

/** Downloads rather than returns: the CSV is streamed straight to the browser. */
export async function downloadUsageCsv(
  accessToken: string,
  range: UsageRange = {},
  scope: "me" | "team" = "me",
): Promise<Blob> {
  const res = await fetch(apiUrl(`/api/v1/usage/export.csv${usageQuery(range, { scope })}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  if (!res.ok) {
    throw new ApiError(`Export failed (${res.status})`, res.status, "export_failed");
  }
  return res.blob();
}

export interface OpsHealth {
  status: string;
  projects: number;
  active_bindings: number;
  work_entities: number;
  failed_sync_jobs: number;
  dlq_depth: number;
  bindings: Array<{
    id: string;
    project_id: string;
    provider: string;
    sync_status: string | null;
    last_error: string | null;
  }>;
  indexing: Array<{ project_id: string; name: string; index_status: string | null }>;
}

export interface OpsDlqResponse {
  count: number;
  items: Array<Record<string, unknown>>;
}

export async function getOpsHealth(accessToken: string): Promise<OpsHealth> {
  const res = await fetch(apiUrl("/api/v1/ops/health"), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<OpsHealth>(res);
}

export async function getOpsDlq(accessToken: string, limit = 20): Promise<OpsDlqResponse> {
  const res = await fetch(apiUrl(`/api/v1/ops/dlq?limit=${limit}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<OpsDlqResponse>(res);
}

export async function retryOpsDlq(accessToken: string): Promise<{ retried: number }> {
  const res = await fetch(apiUrl("/api/v1/ops/dlq/retry"), {
    method: "POST",
    headers: authHeaders(accessToken),
  });
  return parseResponse<{ retried: number }>(res);
}

export async function listWorkItems(
  accessToken: string,
  projectId: string,
  options?: { limit?: number; offset?: number },
): Promise<WorkItemListResponse> {
  const params = new URLSearchParams();
  if (options?.limit != null) params.set("limit", String(options.limit));
  if (options?.offset != null) params.set("offset", String(options.offset));
  const qs = params.toString();
  const res = await fetch(
    apiUrl(`/api/v1/projects/${projectId}/work-items${qs ? `?${qs}` : ""}`),
    {
      headers: authHeaders(accessToken),
      cache: "no-store",
    },
  );
  return parseResponse<WorkItemListResponse>(res);
}

export async function getContextSnapshot(
  accessToken: string,
  projectId: string,
  params?: { work_key?: string; message?: string },
): Promise<ContextSnapshot> {
  const query = new URLSearchParams();
  if (params?.work_key) query.set("work_key", params.work_key);
  if (params?.message) query.set("message", params.message);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const res = await fetch(apiUrl(`/api/v1/projects/${projectId}/context/snapshot${suffix}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ContextSnapshot>(res);
}

export async function confirmContextRelation(
  accessToken: string,
  projectId: string,
  relationId: string,
): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/projects/${projectId}/context/relations/confirm`), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ relation_id: relationId }),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function rejectContextRelation(
  accessToken: string,
  projectId: string,
  relationId: string,
): Promise<void> {
  const res = await fetch(apiUrl(`/api/v1/projects/${projectId}/context/relations/reject`), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ relation_id: relationId }),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export type AgentPlatform =
  | "windows-amd64"
  | "darwin-arm64"
  | "darwin-amd64"
  | "linux-amd64";

export interface AgentReleaseArtifact {
  platform: AgentPlatform | string;
  arch?: string | null;
  filename: string;
  size_bytes?: number | null;
  sha256?: string | null;
  download_url?: string | null;
  available: boolean;
}

export interface AgentReleaseResponse {
  version: string;
  released_at?: string | null;
  notes?: string | null;
  artifacts: AgentReleaseArtifact[];
}

export async function getAgentReleases(): Promise<AgentReleaseResponse> {
  const res = await fetch(apiUrl("/api/v1/agent/releases"), { cache: "no-store" });
  return parseResponse<AgentReleaseResponse>(res);
}

export interface GptSessionItem {
  id: string;
  project_id: string;
  provider: string;
  query_text: string;
  response_summary?: string | null;
  status: string;
  sync_method?: string | null;
  created_at: string;
  completed_at?: string | null;
}

export interface GptSessionListResponse {
  items: GptSessionItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface GptSessionFilters {
  status?: string;
  provider?: string;
  project_id?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export async function listGptSessions(
  accessToken: string,
  filters: GptSessionFilters = {},
): Promise<GptSessionListResponse> {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  if (filters.provider) params.set("provider", filters.provider);
  if (filters.project_id) params.set("project_id", filters.project_id);
  if (filters.q) params.set("q", filters.q);
  params.set("limit", String(filters.limit ?? 20));
  params.set("offset", String(filters.offset ?? 0));

  const res = await fetch(apiUrl(`/api/v1/gpt/sessions?${params.toString()}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<GptSessionListResponse>(res);
}

export interface GptSessionFact {
  id: string;
  fact_text: string;
  file_path?: string | null;
  symbol_name?: string | null;
  status: string;
  provider: string;
  importance?: string;
}

export interface GptSessionDetail {
  id: string;
  project_id: string;
  provider: string;
  query_text: string;
  response_summary?: string | null;
  status: string;
  sync_method?: string | null;
  created_at?: string | null;
  completed_at?: string | null;
  retrieved_context?: {
    symbols?: Array<{
      qualified_name?: string;
      file_path?: string;
      lines?: string;
      summary?: string | null;
      match_channels?: string[];
      kind?: string;
    }>;
    confidence?: number;
    warnings?: string[];
    query_class?: string;
    memories?: unknown[];
    pack?: {
      primary_evidence?: Array<{
        file_path?: string;
        qualified_name?: string;
        start_line?: number;
        end_line?: number;
        match_channels?: string[];
      }>;
      definitions?: Array<{
        file_path?: string;
        qualified_name?: string;
        start_line?: number;
        end_line?: number;
        definition_reason?: string;
      }>;
      coverage?: {
        grounded_entities?: string[];
        uncovered_entities?: string[];
        answerable?: boolean;
      };
    };
    answerability?: {
      answerable?: boolean;
      missing_entities?: string[];
      grounded_entities?: string[];
      reason?: string;
    };
    retrieval_trace?: {
      pack_hash?: string;
      rounds?: unknown[];
      channel_diagnostics?: Array<{
        name?: string;
        path?: string;
        channels?: string[];
        score?: number;
      }>;
    };
    instructions?: string;
  } | null;
  facts?: GptSessionFact[];
}

export async function getGptSessionDetail(
  accessToken: string,
  sessionId: string,
): Promise<GptSessionDetail> {
  const res = await fetch(apiUrl(`/api/v1/gpt/sessions/${sessionId}/detail`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<GptSessionDetail>(res);
}

export async function manualCompleteGptSession(
  accessToken: string,
  body: { session_id?: string; project_id?: string; query_text?: string; response_summary: string },
): Promise<{ session_id: string; status: string; completed_at: string | null }> {
  const res = await fetch(apiUrl("/api/v1/gpt/sessions/manual-complete"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(body),
  });
  return parseResponse(res);
}

// ---- Chat -----------------------------------------------------------------

export type ChatMode = "chat" | "enhance";

export interface WorkPin {
  type: "jira_key" | "notion_url" | "notion_id";
  value: string;
  display: string;
}

export interface ChatConversation {
  id: string;
  project_id: string;
  mode: ChatMode;
  title: string | null;
  canvas_content: string | null;
  pinned_work_keys: { pins: WorkPin[] } | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface CanvasRevision {
  id: string;
  content: string;
  created_at: string;
  label: string | null;
}

export interface ChatMessageRecord {
  id: string;
  role: "user" | "assistant";
  content: string;
  retrieved_context: Record<string, unknown> | null;
  created_at: string | null;
}

export interface ChatConversationDetail extends ChatConversation {
  messages: ChatMessageRecord[];
}

export function chatApiUrl(path: string): string {
  return apiUrl(`/api/v1/chat${path}`);
}

export async function createChatConversation(
  accessToken: string,
  body: { project_id: string; mode: ChatMode },
): Promise<ChatConversation> {
  const res = await fetch(chatApiUrl("/conversations"), {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify(body),
  });
  return parseResponse<ChatConversation>(res);
}

export async function listChatConversations(
  accessToken: string,
  filters: { project_id?: string; mode?: ChatMode } = {},
): Promise<ChatConversation[]> {
  const params = new URLSearchParams();
  if (filters.project_id) params.set("project_id", filters.project_id);
  if (filters.mode) params.set("mode", filters.mode);
  const res = await fetch(chatApiUrl(`/conversations?${params.toString()}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ChatConversation[]>(res);
}

export async function getChatConversation(
  accessToken: string,
  conversationId: string,
): Promise<ChatConversationDetail> {
  const res = await fetch(chatApiUrl(`/conversations/${conversationId}`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<ChatConversationDetail>(res);
}

export async function renameChatConversation(
  accessToken: string,
  conversationId: string,
  title: string,
): Promise<ChatConversation> {
  const res = await fetch(chatApiUrl(`/conversations/${conversationId}`), {
    method: "PATCH",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ title }),
  });
  return parseResponse<ChatConversation>(res);
}

export async function deleteChatConversation(
  accessToken: string,
  conversationId: string,
): Promise<void> {
  const res = await fetch(chatApiUrl(`/conversations/${conversationId}`), {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function updateCanvasContent(
  accessToken: string,
  conversationId: string,
  content: string,
  opts: { checkpoint?: boolean; label?: string } = {},
): Promise<ChatConversation> {
  const res = await fetch(chatApiUrl(`/conversations/${conversationId}/canvas`), {
    method: "PATCH",
    headers: authHeaders(accessToken),
    body: JSON.stringify({
      content,
      checkpoint: opts.checkpoint ?? false,
      label: opts.label ?? null,
    }),
  });
  return parseResponse<ChatConversation>(res);
}

export async function listCanvasRevisions(
  accessToken: string,
  conversationId: string,
): Promise<CanvasRevision[]> {
  const res = await fetch(chatApiUrl(`/conversations/${conversationId}/canvas/revisions`), {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<CanvasRevision[]>(res);
}

export async function restoreCanvasRevision(
  accessToken: string,
  conversationId: string,
  revisionId: string,
): Promise<ChatConversation> {
  const res = await fetch(
    chatApiUrl(`/conversations/${conversationId}/canvas/revisions/${revisionId}/restore`),
    {
      method: "POST",
      headers: authHeaders(accessToken),
    },
  );
  return parseResponse<ChatConversation>(res);
}
