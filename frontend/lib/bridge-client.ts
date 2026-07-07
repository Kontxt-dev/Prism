/** Client helpers for the local Prism Bridge daemon (127.0.0.1:3737). */

import { getApiBaseUrl } from "@/lib/api";

const BRIDGE_HEALTH_URL = "http://127.0.0.1:3737/health";
const TIMEOUT_MS = 3000;

/** Dedupe in-flight pair requests (React Strict Mode fires effects twice). */
const pairInFlight = new Map<string, Promise<{ ok: boolean; error?: string }>>();

export async function checkBridgeHealth(): Promise<boolean> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    const res = await fetch(BRIDGE_HEALTH_URL, {
      signal: controller.signal,
      mode: "cors",
    });
    clearTimeout(timer);
    return res.ok;
  } catch {
    return false;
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

/** Download URL for the Windows Bridge manager (status + disconnect GUI). */
export function bridgeManageBatUrl(): string {
  const api = getApiBaseUrl().replace(/\/$/, "");
  return `${api}/api/v1/connections/bridge/manage.bat?api=${encodeURIComponent(api)}`;
}
