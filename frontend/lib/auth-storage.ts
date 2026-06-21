export interface StoredSession {
  accessToken: string;
  refreshToken: string;
  accessExpiresAt: number;
  refreshExpiresAt: number;
}

const SESSION_STORAGE = "prism_session";

export function getStoredSession(): StoredSession | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem(SESSION_STORAGE);
  if (!raw) return null;

  try {
    const parsed = JSON.parse(raw) as StoredSession;
    if (!parsed.accessToken || !parsed.refreshToken || !parsed.accessExpiresAt) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

export function setStoredSession(session: StoredSession): void {
  localStorage.setItem(SESSION_STORAGE, JSON.stringify(session));
}

export function clearStoredSession(): void {
  localStorage.removeItem(SESSION_STORAGE);
}

export function isAccessTokenExpired(session: StoredSession, bufferMs = 60_000): boolean {
  return Date.now() >= session.accessExpiresAt - bufferMs;
}

export function isRefreshTokenExpired(session: StoredSession): boolean {
  return Date.now() >= session.refreshExpiresAt;
}

export function sessionFromAuthResponse(body: {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  refresh_expires_at: string;
}): StoredSession {
  return {
    accessToken: body.access_token,
    refreshToken: body.refresh_token,
    accessExpiresAt: Date.now() + body.expires_in * 1000,
    refreshExpiresAt: new Date(body.refresh_expires_at).getTime(),
  };
}
