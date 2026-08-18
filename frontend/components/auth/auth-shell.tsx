"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { Moon, Sun } from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { useTheme } from "@/components/providers/theme-provider";
import { LogoMark } from "@/components/ui/logo";

export function RequireAuth({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!loading && !user) {
      router.replace("/login");
    }
  }, [loading, user, router]);

  if (loading) {
    return (
      <div className="relative flex min-h-screen items-center justify-center bg-canvas">
        <div className="pointer-events-none absolute inset-0 bg-auth-glow opacity-50" />
        <div className="relative flex items-center gap-3 rounded-lg border border-line bg-surface px-5 py-3 text-ink-faint shadow-card">
          <div className="dot-indexing" />
          <span className="text-sm">Loading…</span>
        </div>
      </div>
    );
  }

  if (!user) return null;

  return children;
}

export function RedirectIfAuthed({
  children,
  to = "/app",
}: {
  children: React.ReactNode;
  to?: string;
}) {
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!loading && user) {
      router.replace(to);
    }
  }, [loading, user, router, to]);

  if (loading) {
    return (
      <div className="relative flex min-h-screen items-center justify-center bg-canvas">
        <div className="pointer-events-none absolute inset-0 bg-auth-glow opacity-50" />
        <div className="relative flex items-center gap-3 rounded-lg border border-line bg-surface px-5 py-3 text-ink-faint shadow-card">
          <div className="dot-indexing" />
          <span className="text-sm">Loading…</span>
        </div>
      </div>
    );
  }

  if (user) return null;

  return children;
}

export function AuthShell({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-canvas px-6 py-16">
      <div className="pointer-events-none absolute inset-0 bg-auth-glow opacity-70" />

      <AuthThemeButton />

      <div className="relative w-full max-w-[420px]">
        <Link href="/" className="mb-10 flex items-center gap-3">
          <LogoMark size="md" />
          <span className="text-[18px] font-semibold tracking-[-0.03em] text-ink">
            Kontxt<span className="text-brand">.dev</span>
          </span>
        </Link>

        <div className="rounded-xl border border-line bg-surface p-8 shadow-panel light-edge sm:p-9">
          <h1 className="text-[22px] font-semibold tracking-[-0.03em] text-ink sm:text-[26px]">
            {title}
          </h1>
          <p className="mt-2.5 text-[14px] leading-relaxed text-ink-muted">{subtitle}</p>
          <div className="mt-8">{children}</div>
        </div>

        {footer && (
          <div className="mt-7 text-center text-[13px] text-ink-muted">{footer}</div>
        )}
      </div>
    </div>
  );
}

function AuthThemeButton() {
  const { theme, toggleTheme } = useTheme();
  const isDark = theme === "dark";
  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
      className="absolute right-5 top-5 z-10 flex h-9 w-9 items-center justify-center rounded-lg border border-line bg-surface text-ink-muted shadow-card transition hover:text-ink focus-visible:shadow-focus"
    >
      {isDark ? <Sun className="h-4 w-4" strokeWidth={1.75} /> : <Moon className="h-4 w-4" strokeWidth={1.75} />}
    </button>
  );
}
