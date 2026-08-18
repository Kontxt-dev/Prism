"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, LogOut, Mail, Building2, Plug, User } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";

function InfoRow({
  icon: Icon,
  label,
  value,
}: {
  icon: React.ElementType;
  label: string;
  value?: string | null;
}) {
  if (!value) return null;
  return (
    <div className="flex items-start gap-4 border-b border-line py-4 last:border-0">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-elevated">
        <Icon className="h-3.5 w-3.5 text-ink-muted" />
      </div>
      <div>
        <p className="text-[12px] font-medium text-ink-muted">{label}</p>
        <p className="mt-1 text-sm text-ink">{value}</p>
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
    <Container className="py-8 sm:py-10">
      <PageHeader
        eyebrow="Settings"
        title="Account"
        description="Manage your Kontxt.dev account details."
      />

      <div className="mt-8 grid gap-5 lg:grid-cols-[1fr_1.5fr]">
        <div className="card-elevated flex flex-col items-center gap-4 p-6 text-center light-edge">
          <div className="flex h-20 w-20 items-center justify-center rounded-full bg-grad-brand text-[22px] font-semibold text-white shadow-btn ring-4 ring-surface">
            {initials}
          </div>
          {user?.full_name && (
            <p className="font-display text-lg font-semibold text-ink">{user.full_name}</p>
          )}
          <p className="text-[13px] text-ink-soft">{user?.email}</p>
          {user?.is_active && <span className="badge-emerald">Active account</span>}
          <div className="mt-2 w-full border-t border-line pt-4">
            <Button variant="danger" size="sm" onClick={handleSignOut} className="w-full">
              <LogOut className="h-3.5 w-3.5" />
              Sign out
            </Button>
          </div>
        </div>

        <div className="space-y-5">
          <div className="card-elevated px-5 py-2">
            <InfoRow icon={User} label="Full name" value={user?.full_name} />
            <InfoRow icon={Mail} label="Email address" value={user?.email} />
            <InfoRow icon={Building2} label="Company" value={user?.company} />
            {user?.job_title && <InfoRow icon={User} label="Job title" value={user.job_title} />}
          </div>

          <Link
            href="/app/connections"
            className="card-elevated group flex items-center justify-between gap-4 p-5 transition hover:-translate-y-0.5 hover:shadow-card-hover"
          >
            <div className="flex items-center gap-3">
              <div className="flex h-11 w-11 items-center justify-center rounded-[10px] bg-grad-sky text-brand">
                <Plug className="h-5 w-5" strokeWidth={1.75} />
              </div>
              <div>
                <h2 className="font-display text-[15px] font-semibold text-ink">Connections</h2>
                <p className="mt-0.5 text-[13px] text-ink-muted">
                  Desktop Agent, GitHub, Jira, and extensions
                </p>
              </div>
            </div>
            <ArrowRight className="h-4 w-4 text-ink-faint transition group-hover:translate-x-0.5 group-hover:text-brand" />
          </Link>
        </div>
      </div>
    </Container>
  );
}
