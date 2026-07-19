"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Check, ExternalLink, MessageSquare, Plug, RefreshCw, Sparkles } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { GithubIcon } from "@/components/ui/github-icon";
import {
  createPairingCode,
  disconnectGitHub,
  disconnectJira,
  formatApiError,
  getGitHubAuthorizeUrl,
  getJiraAuthorizeUrl,
  listConnectors,
  listExtensionDevices,
  revokeExtensionDevice,
  type ConnectorStatus,
  type ExtensionDeviceDetail,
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
  chatgpt: {
    label: "ChatGPT",
    description:
      "Install the Prism browser extension to get project-aware ChatGPT answers, automatically logged back into Prism.",
    color: "emerald",
  },
  claude: {
    label: "Claude",
    description:
      "Install the Prism browser extension to get project-aware Claude answers, automatically logged back into Prism.",
    color: "emerald",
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

function ExtensionConnectorPanel({
  provider,
  label,
  accessToken,
}: {
  provider: "chatgpt" | "claude";
  label: string;
  accessToken: string;
}) {
  const [code, setCode] = useState<string | null>(null);
  const [expiresAt, setExpiresAt] = useState<string | null>(null);
  const [devices, setDevices] = useState<ExtensionDeviceDetail[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshDevices = useCallback(async () => {
    try {
      const all = await listExtensionDevices(accessToken);
      setDevices(all.filter((d) => d.provider === provider));
    } catch {
      // ignore — panel falls back to the "not paired" state
    }
  }, [accessToken, provider]);

  useEffect(() => {
    void refreshDevices();
  }, [refreshDevices]);

  const generateCode = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await createPairingCode(accessToken);
      setCode(result.code);
      setExpiresAt(new Date(result.expires_at).toLocaleTimeString());
    } catch (err) {
      setError(formatApiError(err, "Could not create pairing code"));
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    setBusy(true);
    setError(null);
    try {
      await Promise.all(devices.map((d) => revokeExtensionDevice(accessToken, d.id)));
      setCode(null);
      await refreshDevices();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  const paired = devices.length > 0;

  return (
    <div className="space-y-3 border-t border-white/[0.06] pt-4">
      {error && <p className="text-xs text-red-300/90">{error}</p>}

      {paired ? (
        <div className="space-y-2">
          <div className="rounded-lg border border-emerald-400/20 bg-emerald-400/[0.05] px-3 py-2">
            <p className="text-[11px] text-emerald-300/90">
              Extension paired — {devices[0].name}
              {devices[0].is_online ? " (online)" : ""}. Ask {label} anything on a connected
              project; Prism context is injected automatically.
            </p>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void disconnect()} disabled={busy}>
            Disconnect
          </Button>
        </div>
      ) : code ? (
        <div className="space-y-2">
          <p className="text-xs text-white/35">Enter this code in the Prism extension popup:</p>
          <div className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 py-2 text-center font-mono text-lg tracking-widest text-white">
            {code}
          </div>
          <p className="text-[11px] text-white/30">Expires at {expiresAt}. Then click Refresh below.</p>
          <Button variant="ghost" size="sm" onClick={() => void refreshDevices()}>
            Refresh
          </Button>
        </div>
      ) : (
        <div className="space-y-2">
          <p className="text-xs text-white/35">
            Install the Prism browser extension for {label}, then click below to get a pairing
            code — no subscription or manual setup required.
          </p>
          <Button variant="cyan" size="sm" onClick={() => void generateCode()} disabled={busy}>
            {busy ? "Generating…" : `Connect ${label}`}
          </Button>
        </div>
      )}
    </div>
  );
}

function ConnectorCard({
  connector,
  onConnect,
  onDisconnect,
  busy,
  accessToken,
}: {
  connector: ConnectorStatus;
  onConnect?: () => void;
  onDisconnect?: () => void;
  busy: boolean;
  accessToken?: string;
}) {
  const meta = PROVIDER_META[connector.provider] ?? {
    label: connector.provider,
    description: "Integration",
    color: "default",
  };
  const isGitHub = connector.provider === "github";
  const isChatGPT = connector.provider === "chatgpt";
  const isClaude = connector.provider === "claude";
  const isExtensionConnector = isChatGPT || isClaude;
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
            ) : isChatGPT ? (
              <MessageSquare
                className={cn(
                  "h-5 w-5",
                  connector.connected ? "text-emerald-300" : "text-white/50",
                )}
              />
            ) : isClaude ? (
              <Sparkles
                className={cn(
                  "h-5 w-5",
                  connector.connected ? "text-emerald-300" : "text-white/50",
                )}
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

      {isExtensionConnector && accessToken && (
        <ExtensionConnectorPanel
          provider={isChatGPT ? "chatgpt" : "claude"}
          label={meta.label}
          accessToken={accessToken}
        />
      )}

      {!isGitHub && !isExtensionConnector && !available && (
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
              accessToken={accessToken ?? undefined}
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
