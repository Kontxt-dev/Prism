"use client";

import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Container } from "@/components/ui/container";

export default function DashboardPage() {
  const { user } = useAuth();

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Account"
        title={`Welcome${user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}`}
        description="You are signed in. Connect a repository from Projects to start code intelligence indexing."
      />

      <div className="mt-10 glass-strong max-w-xl rounded-2xl p-6 sm:p-8">
        <dl className="space-y-5 text-sm">
          <div>
            <dt className="font-mono text-[10px] uppercase tracking-wider text-white/35">Email</dt>
            <dd className="mt-1 text-white/80">{user?.email ?? "—"}</dd>
          </div>
          <div>
            <dt className="font-mono text-[10px] uppercase tracking-wider text-white/35">Name</dt>
            <dd className="mt-1 text-white/80">{user?.full_name ?? "—"}</dd>
          </div>
          <div>
            <dt className="font-mono text-[10px] uppercase tracking-wider text-white/35">Status</dt>
            <dd className="mt-1 text-emerald-300/80">
              {user?.is_active ? "Active session" : "Inactive"}
            </dd>
          </div>
        </dl>
      </div>
    </Container>
  );
}
