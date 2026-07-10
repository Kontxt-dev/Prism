"use client";

import { useRouter } from "next/navigation";
import { PageHeader } from "@/components/app/app-shell";
import { AgentDownload } from "@/components/app/agent-download";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";

export default function SettingsPage() {
  const router = useRouter();
  const { user, logout } = useAuth();

  const handleSignOut = () => {
    void logout().finally(() => router.push("/"));
  };

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Settings"
        title="Account"
        description="Manage your Prism account and sign out."
      />

      <div className="mt-10 glass-strong max-w-xl rounded-2xl p-6 sm:p-8">
        <dl className="space-y-5 text-sm">
          <div>
            <dt className="font-mono text-[10px] uppercase tracking-wider text-white/35">Name</dt>
            <dd className="mt-1 text-white/80">{user?.full_name ?? "—"}</dd>
          </div>
          <div>
            <dt className="font-mono text-[10px] uppercase tracking-wider text-white/35">Email</dt>
            <dd className="mt-1 text-white/80">{user?.email}</dd>
          </div>
          <div>
            <dt className="font-mono text-[10px] uppercase tracking-wider text-white/35">Company</dt>
            <dd className="mt-1 text-white/80">{user?.company ?? "—"}</dd>
          </div>
        </dl>

        <div className="mt-8">
          <Button onClick={handleSignOut} className="glass text-white/70 hover:text-white">
            Sign out
          </Button>
        </div>
      </div>

      <div className="mt-8 glass-strong max-w-xl rounded-2xl p-6 sm:p-8">
        <h2 className="font-display text-lg font-semibold text-white">Prism Agent</h2>
        <p className="mt-2 text-sm text-white/45">
          Install the desktop app to index code on your computer and pair with this account.
        </p>
        <div className="mt-4">
          <AgentDownload compact />
        </div>
      </div>
    </Container>
  );
}
