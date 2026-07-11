"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/components/providers/auth-provider";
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
      <div className="flex min-h-screen items-center justify-center bg-void">
        <div className="flex items-center gap-3 text-white/30">
          <div className="dot-indexing" />
          <span className="font-mono text-xs">Loading…</span>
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
      <div className="flex min-h-screen items-center justify-center bg-void">
        <div className="flex items-center gap-3 text-white/30">
          <div className="dot-indexing" />
          <span className="font-mono text-xs">Loading…</span>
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
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-void px-6 py-16 overflow-hidden">
      {/* Background ambience */}
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_70%_50%_at_50%_-10%,rgba(34,211,238,0.1),transparent_60%)]" />
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_50%_40%_at_80%_80%,rgba(167,139,250,0.05),transparent_50%)]" />
      {/* Top horizontal rule */}
      <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-prism-cyan/20 to-transparent" />

      <div className="relative w-full max-w-[400px]">
        {/* Logo */}
        <Link href="/" className="mb-8 flex items-center gap-3">
          <LogoMark size="sm" />
          <span className="font-display text-[17px] font-bold text-white">Prism</span>
        </Link>

        {/* Card */}
        <div
          className="rounded-2xl border border-white/[0.1] p-8"
          style={{
            background:
              "linear-gradient(155deg, rgba(255,255,255,0.07) 0%, rgba(255,255,255,0.025) 100%)",
            backdropFilter: "blur(24px)",
            boxShadow:
              "inset 0 1px 0 rgba(255,255,255,0.1), 0 20px 60px rgba(0,0,0,0.5)",
          }}
        >
          <h1 className="font-display text-2xl font-bold tracking-tight text-white">{title}</h1>
          <p className="mt-2 text-sm leading-relaxed text-white/45">{subtitle}</p>
          <div className="mt-8">{children}</div>
        </div>

        {/* Footer */}
        {footer && (
          <div className="mt-6 text-center text-sm text-white/35">{footer}</div>
        )}
      </div>
    </div>
  );
}
