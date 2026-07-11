"use client";

import { useRouter } from "next/navigation";
import { LogOut, Mail, Building2, User } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { AgentDownload } from "@/components/app/agent-download";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";

function InfoRow({ icon: Icon, label, value }: { icon: React.ElementType; label: string; value?: string | null }) {
  if (!value) return null;
  return (
    <div className="flex items-start gap-4 py-4 border-b border-white/[0.06] last:border-0">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.03]">
        <Icon className="h-3.5 w-3.5 text-white/35" />
      </div>
      <div>
        <p className="font-mono text-[9px] uppercase tracking-widest text-white/25">{label}</p>
        <p className="mt-1 text-sm text-white/75">{value}</p>
      </div>
    </div>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const { user, logout } = useAuth();

  const handleSignOut = () => {
    void logout().finally(() => router.push("/"));
  };

  const initials = user?.full_name
    ? user.full_name
        .split(" ")
        .map((n) => n[0])
        .slice(0, 2)
        .join("")
        .toUpperCase()
    : user?.email?.[0]?.toUpperCase() ?? "?";

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Settings"
        title="Account"
        description="Manage your Prism account details."
      />

      <div className="mt-10 grid gap-6 lg:grid-cols-[1fr_1.5fr]">
        {/* Left: Avatar + sign out */}
        <div className="card-elevated rounded-2xl p-6 flex flex-col items-center text-center gap-4">
          <div className="flex h-20 w-20 items-center justify-center rounded-2xl bg-gradient-to-br from-prism-cyan/30 to-prism-violet/30 ring-1 ring-white/10">
            <span className="font-display text-2xl font-bold text-white/90">{initials}</span>
          </div>
          {user?.full_name && (
            <p className="font-display text-lg font-semibold text-white">{user.full_name}</p>
          )}
          <p className="font-mono text-[11px] text-white/40">{user?.email}</p>
          {user?.is_active && (
            <span className="badge-emerald">Active account</span>
          )}
          <div className="mt-2 w-full border-t border-white/[0.06] pt-4">
            <Button
              variant="danger"
              size="sm"
              onClick={handleSignOut}
              className="w-full"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign out
            </Button>
          </div>
        </div>

        {/* Right: Details */}
        <div className="space-y-6">
          <div className="card-elevated rounded-2xl px-5 py-2">
            <InfoRow icon={User} label="Full name" value={user?.full_name} />
            <InfoRow icon={Mail} label="Email address" value={user?.email} />
            <InfoRow icon={Building2} label="Company" value={user?.company} />
            {user?.job_title && (
              <div className="flex items-start gap-4 py-4 border-b border-white/[0.06] last:border-0">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.03]">
                  <User className="h-3.5 w-3.5 text-white/35" />
                </div>
                <div>
                  <p className="font-mono text-[9px] uppercase tracking-widest text-white/25">Job title</p>
                  <p className="mt-1 text-sm text-white/75">{user.job_title}</p>
                </div>
              </div>
            )}
          </div>

          {/* Agent download */}
          <div className="card-elevated rounded-2xl p-5">
            <h2 className="font-display text-[15px] font-semibold text-white mb-1">
              Prism Agent
            </h2>
            <p className="mb-4 text-sm text-white/40">
              Install the desktop app to index code on your computer and sync with this account.
            </p>
            <AgentDownload compact />
          </div>
        </div>
      </div>
    </Container>
  );
}
