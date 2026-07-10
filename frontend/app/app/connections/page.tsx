"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Plug } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { GithubIcon } from "@/components/ui/github-icon";
import {
  disconnectGitHub,
  formatApiError,
  getGitHubAuthorizeUrl,
  listConnectors,
  type ConnectorStatus,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";

const PROVIDER_META: Record<string, { label: string; description: string; href?: string }> = {
  github: {
    label: "GitHub",
    description: "Index committed code from repositories. Hybrid mode merges with your local agent.",
    href: "/app/connections/github",
  },
  sentry: {
    label: "Sentry",
    description: "Surface production errors in Plane 3 prompts (coming soon).",
  },
  jira: {
    label: "Jira",
    description: "Link issues to code symbols (coming soon).",
  },
  cursor: {
    label: "Cursor",
    description: "Compile context-aware prompts for your IDE (coming soon).",
  },
};

export default function ConnectionsPage() {
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [connectors, setConnectors] = useState<ConnectorStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!accessToken) {
      setLoading(false);
      setError("Sign in again to load connections.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      setConnectors(await listConnectors(accessToken));
    } catch (err) {
      setError(formatApiError(err, "Failed to load connections"));
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
  }, [load]);

  const connectGitHub = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const url = await getGitHubAuthorizeUrl(accessToken);
      window.location.href = url;
    } catch (err) {
      setError(formatApiError(err, "GitHub connect failed"));
      setBusy(false);
    }
  };

  const disconnect = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await disconnectGitHub(accessToken);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Container className="py-10">
      <PageHeader
        eyebrow="Plane 2"
        title="Connections"
        description="Connect GitHub for remote indexing, then pair the Prism Agent for local WIP deltas."
      />

      {error && (
        <p className="mt-6 rounded-xl border border-red-500/20 bg-red-500/10 px-4 py-3 text-sm text-red-200">
          {error}
        </p>
      )}

      {loading ? (
        <p className="mt-10 font-mono text-xs text-white/35">Loading connections…</p>
      ) : (
        <div className="mt-8 grid gap-4 sm:grid-cols-2">
          {connectors.map((connector) => {
            const meta = PROVIDER_META[connector.provider] ?? {
              label: connector.provider,
              description: "Integration",
            };
            const isGitHub = connector.provider === "github";
            return (
              <div
                key={connector.provider}
                className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-5"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3">
                    {isGitHub ? (
                      <GithubIcon className="text-white/70" />
                    ) : (
                      <Plug className="h-5 w-5 text-white/40" />
                    )}
                    <div>
                      <h2 className="font-display text-lg font-semibold text-white">{meta.label}</h2>
                      <p className="mt-1 text-sm text-white/45">{meta.description}</p>
                    </div>
                  </div>
                  <span
                    className={
                      connector.connected
                        ? "rounded-full bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300"
                        : "rounded-full bg-white/[0.06] px-2 py-0.5 font-mono text-[10px] text-white/40"
                    }
                  >
                    {connector.connected ? "Connected" : connector.configured ? "Available" : "Soon"}
                  </span>
                </div>

                {connector.connected && connector.login && (
                  <p className="mt-3 font-mono text-[11px] text-white/35">@{connector.login}</p>
                )}

                <div className="mt-4 flex flex-wrap gap-2">
                  {isGitHub && !connector.configured && (
                    <p className="text-xs text-white/40">
                      Add <span className="font-mono">GITHUB_CLIENT_ID</span> and{" "}
                      <span className="font-mono">GITHUB_CLIENT_SECRET</span> to backend{" "}
                      <span className="font-mono">.env</span>, then restart Docker.
                    </p>
                  )}
                  {isGitHub && connector.configured && !connector.connected && (
                    <Button onClick={() => void connectGitHub()} disabled={busy}>
                      Connect GitHub
                    </Button>
                  )}
                  {isGitHub && connector.connected && meta.href && (
                    <Link
                      href={meta.href}
                      className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-white/[0.08] px-5 text-sm font-medium text-white transition hover:bg-white/[0.12]"
                    >
                      Browse repositories
                    </Link>
                  )}
                  {isGitHub && connector.connected && (
                    <Button
                      onClick={() => void disconnect()}
                      disabled={busy}
                      className="text-white/50 hover:text-white/80"
                    >
                      Disconnect
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {!loading && user && (
        <p className="mt-8 font-mono text-[10px] text-white/30">Signed in as {user.email}</p>
      )}
    </Container>
  );
}
