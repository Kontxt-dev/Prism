/** Client helpers for the local Prism Bridge daemon (127.0.0.1:3737). */

import { getApiBaseUrl } from "@/lib/api";

const BRIDGE_BASE = "http://127.0.0.1:3737";
const BRIDGE_HEALTH_URL = `${BRIDGE_BASE}/health`;
const TIMEOUT_MS = 3000;

export interface BridgeHealthResponse {
  status: string;
  service: string;
  paired: boolean;
  pending_events: number;
  hooks_installed: boolean;
  mcp_configured: boolean;
  mcp_path?: string;
  mcp_url?: string;
  active_workspace?: string;
  last_hook_at?: string;
  last_hook_name?: string;
  last_hook_event?: string;
  last_hook_file?: string;
  last_hook_source?: string;
  hook_count: number;
  cursor_live: boolean;
  log_path?: string;
  hook_log_path?: string;
  bridge_version?: string;
  daemon_started_at?: string;
}

/** Dedupe in-flight pair requests (React Strict Mode fires effects twice). */
const pairInFlight = new Map<string, Promise<{ ok: boolean; error?: string }>>();

export interface BridgeWorkspaceEntry {
  name: string;
  path: string;
  last_opened: string;
}

export interface BridgeRecentWorkspacesResponse {
  workspaces: BridgeWorkspaceEntry[];
  available: boolean;
  message?: string;
}

export interface BridgePickJobResponse {
  job_id: string;
  status: "pending" | "done" | "cancelled" | "error";
  path?: string;
  error?: string;
  poll_url?: string;
}

export interface BridgeSyncResponse {
  status: string;
  path: string;
  message: string;
}

export async function checkBridgeHealth(): Promise<boolean> {
  const health = await getBridgeHealthDetailed();
  return health !== null && health.status === "ok";
}

/** Full local Bridge diagnostics from GET /health. */
export async function getBridgeHealthDetailed(): Promise<BridgeHealthResponse | null> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    const res = await fetch(BRIDGE_HEALTH_URL, {
      signal: controller.signal,
      mode: "cors",
    });
    clearTimeout(timer);
    if (!res.ok) return null;
    return (await res.json()) as BridgeHealthResponse;
  } catch {
    return null;
  }
}

async function doLocalPair(localPairUrl: string): Promise<{ ok: boolean; error?: string }> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    const res = await fetch(localPairUrl, {
      method: "GET",
      signal: controller.signal,
      mode: "cors",
    });
    clearTimeout(timer);
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { error?: string };
      return { ok: false, error: body.error ?? `Bridge returned ${res.status}` };
    }
    return { ok: true };
  } catch (err) {
    const message = err instanceof Error ? err.message : "Bridge not reachable";
    if (message.includes("abort") || message.includes("Failed to fetch")) {
      return { ok: false, error: undefined };
    }
    return { ok: false, error: message };
  }
}

export async function tryLocalPair(
  localPairUrl: string,
): Promise<{ ok: boolean; error?: string }> {
  const existing = pairInFlight.get(localPairUrl);
  if (existing) {
    return existing;
  }
  const promise = doLocalPair(localPairUrl).finally(() => {
    pairInFlight.delete(localPairUrl);
  });
  pairInFlight.set(localPairUrl, promise);
  return promise;
}

/** List recently opened Cursor project folders from the local bridge. */
export async function listBridgeRecentWorkspaces(
  query = "",
): Promise<BridgeRecentWorkspacesResponse> {
  const url = new URL(`${BRIDGE_BASE}/v1/workspaces/recent`);
  if (query.trim()) {
    url.searchParams.set("q", query.trim());
  }
  const res = await fetch(url.toString(), { mode: "cors" });
  if (!res.ok) {
    throw new Error(`Bridge returned ${res.status}`);
  }
  return res.json() as Promise<BridgeRecentWorkspacesResponse>;
}

/** Open native folder picker via bridge (async job + poll). */
export async function pickBridgeWorkspace(
  onStatus?: (status: string) => void,
): Promise<string | null> {
  const startRes = await fetch(`${BRIDGE_BASE}/v1/workspaces/pick`, {
    method: "POST",
    mode: "cors",
  });
  if (startRes.status !== 202) {
    const body = (await startRes.json().catch(() => ({}))) as { error?: string };
    throw new Error(body.error ?? `Picker failed (${startRes.status})`);
  }
  const started = (await startRes.json()) as BridgePickJobResponse;
  const jobId = started.job_id;
  if (!jobId) {
    throw new Error("Bridge did not return a pick job id");
  }

  onStatus?.("pending");
  const deadline = Date.now() + 5 * 60 * 1000;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 500));
    const pollRes = await fetch(`${BRIDGE_BASE}/v1/workspaces/pick/${jobId}`, {
      mode: "cors",
    });
    if (!pollRes.ok) {
      throw new Error(`Pick poll failed (${pollRes.status})`);
    }
    const job = (await pollRes.json()) as BridgePickJobResponse;
    onStatus?.(job.status);
    if (job.status === "done" && job.path) {
      return job.path;
    }
    if (job.status === "cancelled") {
      return null;
    }
    if (job.status === "error") {
      throw new Error(job.error ?? "Folder picker failed");
    }
  }
  throw new Error("Folder picker timed out");
}

/** Sync a workspace path through the local bridge (registers with Prism API). */
export async function syncBridgeWorkspace(path: string): Promise<BridgeSyncResponse> {
  const res = await fetch(`${BRIDGE_BASE}/v1/workspaces/sync`, {
    method: "POST",
    mode: "cors",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path }),
  });
  const body = (await res.json().catch(() => ({}))) as BridgeSyncResponse & { error?: string };
  if (!res.ok) {
    throw new Error(body.error ?? `Sync failed (${res.status})`);
  }
  return body;
}

/** Download URL for the Windows Bridge manager (status + disconnect GUI). */
export function bridgeManageBatUrl(): string {
  const api = getApiBaseUrl().replace(/\/$/, "");
  return `${api}/api/v1/connections/bridge/manage.bat?api=${encodeURIComponent(api)}`;
}
