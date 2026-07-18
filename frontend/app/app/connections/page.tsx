"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Check, ExternalLink, Plug, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { GithubIcon } from "@/components/ui/github-icon";
import {
  disconnectGitHub,
  disconnectJira,
  formatApiError,
  getGitHubAuthorizeUrl,
  getJiraAuthorizeUrl,
  listConnectors,
  type ConnectorStatus,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

const PROVIDER_META: Record<
  string,
  { label: string; description: string; href?: string; color: string }
> = {
  github: {
    label: "GitHub",
    description:
      "Index committed code from any repository. Hybrid mode merges remote commits with your local WIP.",
    href: "/app/connections/github",
    color: "white",
  },
  sentry: {
    label: "Sentry",
    description: "Surface production errors inline with code symbols in Plane 3.",
    color: "violet",
  },
  jira: {
    label: "Jira",
    description: "Link issues and tickets directly to the code symbols they touch.",
    href: "/app/connections/jira",
    color: "blue",
  },
  cursor: {
    label: "Cursor",
    description: "Compile context-aware prompts scoped to your indexed codebase.",
    color: "cyan",
  },
};

function ConnectorCard({
  connector,
  onConnect,
  onDisconnect,
  busy,
}: {
  connector: ConnectorStatus;
  onConnect?: () => void;
  onDisconnect?: () => void;
  busy: boolean;
}) {
  const meta = PROVIDER_META[connector.provider] ?? {
    label: connector.provider,
    description: "Integration",
    color: "default",
  };
  const isGitHub = connector.provider === "github";
  const available = connector.configured || connector.connected;

  return (
    <div
      className={cn(
        "card-elevated flex flex-col gap-5 rounded-2xl p-5 transition-all duration-300",
        connector.connected &&
          "border-emerald-400/20 shadow-[0_0_30px_rgba(52,211,153,0.05)]",
        !available && "opacity-60",
      )}
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className={cn(
              "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border",
              connector.connected
                ? "border-emerald-400/20 bg-emerald-400/[0.08]"
                : "border-white/[0.1] bg-white/[0.04]",
            )}
          >
            {isGitHub ? (
              <GithubIcon
                className={cn(connector.connected ? "text-white" : "text-white/50")}
              />
            ) : (
              <Plug
                className={cn(
                  "h-5 w-5",
                  connector.connected ? "text-emerald-300" : "text-white/30",
                )}
              />
            )}
          </div>
          <div>
            <h2 className="font-display text-[15px] font-semibold text-white">{meta.label}</h2>
            {connector.connected && connector.login && (
              <p className="mt-0.5 font-mono text-[10px] text-white/40">@{connector.login}</p>
            )}
          </div>
        </div>

        <span
          className={cn(
            connector.connected
              ? "badge-emerald"
              : connector.configured
                ? "badge-muted"
                : "badge-muted opacity-50",
          )}
        >
          {connector.connected ? (
            <>
              <Check className="mr-1 h-2.5 w-2.5" />
              Connected
            </>
          ) : connector.configured ? (
            "Available"
          ) : (
            "Coming soon"
          )}
        </span>
      </div>

      {/* Description */}
      <p className="text-sm leading-relaxed text-white/45">{meta.description}</p>

      {/* Actions */}
      {isGitHub && (
        <div className="flex flex-wrap items-center gap-2.5 border-t border-white/[0.06] pt-4">
          {!connector.configured && (
            <p className="text-xs text-white/35">
              Add{" "}
              <code className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-white/50">
                GITHUB_CLIENT_ID
              </code>{" "}
              +{" "}
              <code className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-white/50">
                GITHUB_CLIENT_SECRET
              </code>{" "}
              to backend <code className="font-mono text-white/40">.env</code>.
            </p>
          )}
          {connector.configured && !connector.connected && (
            <Button variant="cyan" size="sm" onClick={onConnect} disabled={busy}>
              Connect GitHub
            </Button>
          )}
          {connector.connected && meta.href && (
            <Link
              href={meta.href}
              className="inline-flex h-9 items-center gap-2 rounded-xl border border-white/[0.1] bg-white/[0.06] px-4 text-sm font-medium text-white/80 transition hover:bg-white/[0.1] hover:text-white"
            >
              Browse repositories
              <ExternalLink className="h-3.5 w-3.5 opacity-60" />
            </Link>
          )}
          {connector.connected && (
            <Button variant="ghost" size="sm" onClick={onDisconnect} disabled={busy}>
              Disconnect
            </Button>
          )}
        </div>
      )}

      {!isGitHub && !available && (
        <div className="border-t border-white/[0.06] pt-4">
          <p className="text-xs text-white/25">Coming in a future release</p>
        </div>
      )}
    </div>
  );
}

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

  const connectJira = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      const url = await getJiraAuthorizeUrl(accessToken);
      window.location.href = url;
    } catch (err) {
      setError(formatApiError(err, "Jira connect failed"));
      setBusy(false);
    }
  };

  const disconnectJiraAccount = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await disconnectJira(accessToken);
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
        eyebrow="Integrations"
        title="Connections"
        description="Connect GitHub for remote indexing, then pair the Prism Agent for local WIP deltas."
        action={
          <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            Refresh
          </Button>
        }
      />

      {error && (
        <div className="mt-6 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3">
          <p className="text-sm text-red-200/90">{error}</p>
        </div>
      )}

      {loading ? (
        <div className="mt-8 grid gap-4 sm:grid-cols-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="skeleton h-44 rounded-2xl" />
          ))}
        </div>
      ) : (
        <div className="mt-8 grid gap-4 sm:grid-cols-2">
          {connectors.map((connector) => (
            <ConnectorCard
              key={connector.provider}
              connector={connector}
              onConnect={
                connector.provider === "github"
                  ? () => void connectGitHub()
                  : connector.provider === "jira"
                    ? () => void connectJira()
                    : undefined
              }
              onDisconnect={
                connector.provider === "github"
                  ? () => void disconnect()
                  : connector.provider === "jira"
                    ? () => void disconnectJiraAccount()
                    : undefined
              }
              busy={busy}
            />
          ))}
        </div>
      )}

      {!loading && user && (
        <p className="mt-10 font-mono text-[10px] text-white/20">
          Signed in as {user.email}
        </p>
      )}
    </Container>
  );
}
