"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/components/providers/auth-provider";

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
        <p className="font-mono text-sm text-white/40">Loading…</p>
      </div>
    );
  }

  if (!user) {
    return null;
  }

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
        <p className="font-mono text-sm text-white/40">Loading…</p>
      </div>
    );
  }

  if (user) {
    return null;
  }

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
    <div className="flex min-h-screen flex-col items-center justify-center bg-void px-6 py-16">
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_70%_50%_at_50%_-10%,rgba(34,211,238,0.08),transparent_60%)]" />
      <div className="relative w-full max-w-md">
        <Link href="/" className="mb-8 inline-block font-display text-lg font-bold text-white">
          Prism
        </Link>
        <div className="glass-strong rounded-2xl p-8">
          <h1 className="heading-display text-2xl">{title}</h1>
          <p className="mt-2 text-sm leading-relaxed text-white/50">{subtitle}</p>
          <div className="mt-8">{children}</div>
        </div>
        {footer && <div className="mt-6 text-center text-sm text-white/40">{footer}</div>}
      </div>
    </div>
  );
}
