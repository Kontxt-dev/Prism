import { authJson } from "@/lib/api-client";
import type {
  ActiveWorkspace,
  ConnectStartResponse,
  ConnectionDetail,
  ConnectionList,
  PairStartResponse,
} from "@/lib/types/backend";

export async function listConnections(): Promise<ConnectionList> {
  return authJson<ConnectionList>("/api/v1/connections");
}

export async function getActiveWorkspace(): Promise<ActiveWorkspace> {
  return authJson<ActiveWorkspace>("/api/v1/connections/cursor/workspace");
}

export async function syncCursorWorkspace(path: string): Promise<{ project_id: string | null; path: string; message: string }> {
  return authJson("/api/v1/connections/cursor/sync-workspace", {
    method: "POST",
    body: JSON.stringify({ path }),
  });
}

export async function getConnection(connectorSlug: string): Promise<ConnectionDetail> {
  return authJson<ConnectionDetail>(`/api/v1/connections/${connectorSlug}`);
}

export async function startConnection(connectorSlug: string): Promise<ConnectStartResponse> {
  return authJson<ConnectStartResponse>(`/api/v1/connections/${connectorSlug}/connect`, {
    method: "POST",
  });
}

/** Prod pairing flow — returns an 8-char code to show the user */
export async function startPairing(connectorSlug: string): Promise<PairStartResponse> {
  return authJson<PairStartResponse>(`/api/v1/connections/${connectorSlug}/pair`, {
    method: "POST",
  });
}

export async function disconnectConnection(connectorSlug: string): Promise<ConnectionDetail> {
  return authJson<ConnectionDetail>(`/api/v1/connections/${connectorSlug}/disconnect`, {
    method: "POST",
  });
}
