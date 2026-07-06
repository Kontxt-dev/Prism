import { authJson } from "@/lib/api-client";
import type {
  ConnectStartResponse,
  ConnectionDetail,
  ConnectionList,
} from "@/lib/types/backend";

export async function listConnections(): Promise<ConnectionList> {
  return authJson<ConnectionList>("/api/v1/connections");
}

export async function getConnection(connectorSlug: string): Promise<ConnectionDetail> {
  return authJson<ConnectionDetail>(`/api/v1/connections/${connectorSlug}`);
}

export async function startConnection(connectorSlug: string): Promise<ConnectStartResponse> {
  return authJson<ConnectStartResponse>(`/api/v1/connections/${connectorSlug}/connect`, {
    method: "POST",
  });
}

export async function disconnectConnection(connectorSlug: string): Promise<ConnectionDetail> {
  return authJson<ConnectionDetail>(`/api/v1/connections/${connectorSlug}/disconnect`, {
    method: "POST",
  });
}
