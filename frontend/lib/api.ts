const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export function getApiBaseUrl(): string {
  return API_URL;
}

export function formatApiError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof TypeError) {
    return `Cannot reach the API at ${API_URL}. Start the backend with: docker compose up backend`;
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
  company?: string | null;
  job_title?: string | null;
  is_active: boolean;
  created_at: string;
  terms_accepted_at?: string | null;
  terms_version?: string | null;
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

function authHeaders(token?: string): HeadersInit {
  const headers: HeadersInit = { "Content-Type": "application/json" };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

export async function checkHealth(): Promise<HealthResponse> {
  const res = await fetch(`${API_URL}/api/v1/health`, { cache: "no-store" });
  return parseResponse<HealthResponse>(res);
}

export async function registerAccount(payload: RegisterPayload): Promise<AuthResponse> {
  const res = await fetch(`${API_URL}/api/v1/auth/register`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify(payload),
  });
  return parseResponse<AuthResponse>(res);
}

export async function loginAccount(email: string, password: string): Promise<AuthResponse> {
  const res = await fetch(`${API_URL}/api/v1/auth/login`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ email, password }),
  });
  return parseResponse<AuthResponse>(res);
}

export async function refreshSession(refreshToken: string): Promise<AuthResponse> {
  const res = await fetch(`${API_URL}/api/v1/auth/refresh`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  return parseResponse<AuthResponse>(res);
}

export async function logoutSession(accessToken: string, refreshToken: string): Promise<void> {
  const res = await fetch(`${API_URL}/api/v1/auth/logout`, {
    method: "POST",
    headers: authHeaders(accessToken),
    body: JSON.stringify({ refresh_token: refreshToken }),
  });

  if (!res.ok && res.status !== 204) {
    await parseResponse(res);
  }
}

export async function getCurrentUser(accessToken: string): Promise<User> {
  const res = await fetch(`${API_URL}/api/v1/users/me`, {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<User>(res);
}

export async function getSessionInfo(accessToken: string): Promise<SessionInfoResponse> {
  const res = await fetch(`${API_URL}/api/v1/auth/session`, {
    headers: authHeaders(accessToken),
    cache: "no-store",
  });
  return parseResponse<SessionInfoResponse>(res);
}
