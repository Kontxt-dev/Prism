"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { LogoMark } from "@/components/ui/logo";
import { checkHealth, type HealthResponse } from "@/lib/api";

export default function AppDashboardPage() {
  const { user, logout } = useAuth();
  const router = useRouter();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  useEffect(() => {
    checkHealth()
      .then(setHealth)
      .catch(() => setHealthError("Could not reach the API"));
  }, []);

  const handleSignOut = () => {
    void logout().finally(() => {
      router.push("/");
    });
  };

  return (
    <>
      <header className="border-b border-white/[0.06]">
        <Container className="flex h-16 items-center justify-between">
          <Link href="/app" className="flex items-center gap-3">
            <LogoMark size="sm" />
            <span className="font-display text-base font-bold">Prism</span>
          </Link>
          <div className="flex items-center gap-3">
            <span className="hidden font-mono text-[11px] text-white/40 sm:inline">{user?.email}</span>
            <Button onClick={handleSignOut} className="glass h-9 px-4 text-xs text-white/70 hover:text-white">
              Sign out
            </Button>
          </div>
        </Container>
      </header>

      <Container className="py-12">
        <div className="max-w-2xl">
          <p className="eyebrow">Workspace</p>
          <h1 className="heading-display mt-3 text-3xl sm:text-4xl">Welcome back</h1>
          <p className="body-lg mt-4">
            Your account is connected to the Prism API. Task orchestration and the full pipeline land in upcoming
            releases — for now, auth and account access are live.
          </p>
        </div>

        <div className="mt-10 grid gap-4 sm:grid-cols-2">
          <div className="glass-strong rounded-2xl p-6">
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Account</p>
            <p className="mt-3 font-display text-lg font-semibold text-white">
              {user?.full_name ?? user?.email}
            </p>
            <p className="mt-2 font-mono text-xs text-white/40">
              {user?.email} · ID {user?.id.slice(0, 8)}… ·{" "}
              {user?.created_at ? new Date(user.created_at).toLocaleDateString() : "—"}
            </p>
          </div>

          <div className="glass-strong rounded-2xl p-6">
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">API status</p>
            {health ? (
              <>
                <p className="mt-3 font-display text-lg font-semibold text-white capitalize">{health.status}</p>
                <p className="mt-2 font-mono text-xs text-white/40">
                  {health.service} v{health.version}
                </p>
              </>
            ) : (
              <p className="mt-3 text-sm text-white/50">{healthError ?? "Checking…"}</p>
            )}
          </div>
        </div>

        <div className="mt-8 rounded-2xl border border-white/[0.08] bg-white/[0.02] p-6">
          <p className="font-display text-base font-semibold text-white/90">What&apos;s next</p>
          <ul className="mt-4 space-y-2 text-sm text-white/50">
            <li>· Connect context sources from the integrations panel</li>
            <li>· Create tasks and run the orchestration pipeline</li>
            <li>· Export scoped prompts to your AI assistant</li>
          </ul>
          <Link href="/#pipeline" className="mt-5 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan">
            See how the pipeline works →
          </Link>
        </div>
      </Container>
    </>
  );
}
