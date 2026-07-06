import { getStoredSession } from "@/lib/auth-storage";
import { ApiError, formatApiError } from "@/lib/api";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export { formatApiError, ApiError };

export function getApiBaseUrl(): string {
  return API_URL;
}

interface ApiErrorBody {
  error?: string;
  message?: string;
  correlation_id?: string;
}

export async function parseResponse<T>(res: Response): Promise<T> {
  if (res.status === 204) {
    return undefined as T;
  }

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

export function getAccessToken(): string | null {
  return getStoredSession()?.accessToken ?? null;
}

export async function authFetch(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const token = getAccessToken();
  if (!token) {
    throw new ApiError("Not authenticated", 401, "unauthorized");
  }

  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  return fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store" });
}

export async function authJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await authFetch(path, init);
  return parseResponse<T>(res);
}
