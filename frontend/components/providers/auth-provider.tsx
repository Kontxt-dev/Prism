"use client";

import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ApiError,
  getCurrentUser,
  loginAccount,
  logoutSession,
  refreshSession,
  registerAccount,
  type AuthResponse,
  type RegisterPayload,
  type User,
} from "@/lib/api";
import {
  clearStoredSession,
  getStoredSession,
  isAccessTokenExpired,
  isRefreshTokenExpired,
  sessionFromAuthResponse,
  setStoredSession,
  type StoredSession,
} from "@/lib/auth-storage";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  teamRole: string | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  register: (payload: RegisterPayload) => Promise<AuthResponse>;
  applySession: (response: AuthResponse) => void;
  refreshUser: () => Promise<User | null>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const REFRESH_BUFFER_MS = 60_000;

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sessionRef = useRef<StoredSession | null>(null);

  const clearRefreshTimer = useCallback(() => {
    if (refreshTimerRef.current) {
      clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }
  }, []);

  const persistSession = useCallback(
    (response: AuthResponse) => {
      const session = sessionFromAuthResponse(response);
      sessionRef.current = session;
      setStoredSession(session);
      setUser(response.user);
      return session;
    },
    [],
  );

  const scheduleRefresh = useCallback(
    (session: StoredSession) => {
      clearRefreshTimer();
      if (isRefreshTokenExpired(session)) {
        return;
      }

      const delay = Math.max(0, session.accessExpiresAt - Date.now() - REFRESH_BUFFER_MS);
      refreshTimerRef.current = setTimeout(() => {
        void (async () => {
          const current = sessionRef.current ?? getStoredSession();
          if (!current || isRefreshTokenExpired(current)) {
            clearStoredSession();
            sessionRef.current = null;
            setUser(null);
            return;
          }

          try {
            const refreshed = await refreshSession(current.refreshToken);
            const nextSession = persistSession(refreshed);
            scheduleRefresh(nextSession);
          } catch {
            clearStoredSession();
            sessionRef.current = null;
            setUser(null);
          }
        })();
      }, delay);
    },
    [clearRefreshTimer, persistSession],
  );

  const applySession = useCallback(
    (response: AuthResponse) => {
      const session = persistSession(response);
      scheduleRefresh(session);
    },
    [persistSession, scheduleRefresh],
  );

  const refreshUser = useCallback(async (): Promise<User | null> => {
    const session = sessionRef.current ?? getStoredSession();
    if (!session) return null;
    const profile = await getCurrentUser(session.accessToken);
    setUser(profile);
    return profile;
  }, []);

  const resolveActiveSession = useCallback(async (): Promise<StoredSession | null> => {
    const stored = getStoredSession();
    if (!stored) {
      return null;
    }

    if (isRefreshTokenExpired(stored)) {
      clearStoredSession();
      return null;
    }

    if (!isAccessTokenExpired(stored)) {
      sessionRef.current = stored;
      return stored;
    }

    try {
      const refreshed = await refreshSession(stored.refreshToken);
      const session = persistSession(refreshed);
      return session;
    } catch {
      clearStoredSession();
      return null;
    }
  }, [persistSession]);

  const bootstrap = useCallback(async () => {
    try {
      const session = await resolveActiveSession();
      if (!session) {
        setUser(null);
        return;
      }

      const profile = await getCurrentUser(session.accessToken);
      setUser(profile);
      scheduleRefresh(session);
    } catch {
      clearStoredSession();
      sessionRef.current = null;
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, [resolveActiveSession, scheduleRefresh]);

  useEffect(() => {
    if (pathname === "/") {
      setLoading(false);
      const runBootstrap = () => void bootstrap();
      const idleWindow = window as Window & {
        requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
        cancelIdleCallback?: (id: number) => void;
      };
      const idleId = idleWindow.requestIdleCallback
        ? idleWindow.requestIdleCallback(runBootstrap, { timeout: 2500 })
        : window.setTimeout(runBootstrap, 1500);

      return () => {
        clearRefreshTimer();
        if (idleWindow.cancelIdleCallback) {
          idleWindow.cancelIdleCallback(idleId);
        } else {
          window.clearTimeout(idleId);
        }
      };
    }

    void bootstrap();
    return () => {
      clearRefreshTimer();
    };
  }, [bootstrap, clearRefreshTimer, pathname]);

  useEffect(() => {
    if (loading || !user) return;
    if (user.must_change_password && pathname !== "/set-password") {
      router.replace("/set-password");
      return;
    }
    if (
      !user.must_change_password &&
      !user.team &&
      !pathname.startsWith("/app/setup-team")
    ) {
      router.replace("/app/setup-team");
    }
  }, [user, loading, router, pathname]);

  const login = useCallback(
    async (email: string, password: string) => {
      const trimmedEmail = email.trim();
      if (!trimmedEmail || !password) {
        throw new ApiError("Email and password are required", 400, "validation_error");
      }

      const result = await loginAccount(trimmedEmail, password);
      const session = persistSession(result);
      scheduleRefresh(session);
    },
    [persistSession, scheduleRefresh],
  );

  const logout = useCallback(async () => {
    clearRefreshTimer();
    const session = sessionRef.current ?? getStoredSession();
    if (session) {
      try {
        await logoutSession(session.accessToken, session.refreshToken);
      } catch {
        // Local sign-out still proceeds if the API is unreachable.
      }
    }
    clearStoredSession();
    sessionRef.current = null;
    setUser(null);
  }, [clearRefreshTimer]);

  const register = useCallback(
    async (payload: RegisterPayload) => {
      const result = await registerAccount(payload);
      const session = persistSession(result);
      scheduleRefresh(session);
      return result;
    },
    [persistSession, scheduleRefresh],
  );

  const value = useMemo(
    () => ({
      user,
      loading,
      teamRole: user?.team?.role ?? null,
      login,
      logout,
      register,
      applySession,
      refreshUser,
    }),
    [user, loading, login, logout, register, applySession, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
