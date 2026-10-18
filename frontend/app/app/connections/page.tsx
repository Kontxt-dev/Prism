"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, RefreshCw, Trash2, X } from "lucide-react";
import { AgentDownload } from "@/components/app/agent-download";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { useAuth } from "@/components/providers/auth-provider";
import {
  createPairingCode,
  disconnectElasticsearch,
  disconnectGitHub,
  disconnectGrafana,
  disconnectJira,
  disconnectLinear,
  disconnectNotion,
  disconnectSplunk,
  formatApiError,
  getGitHubAuthorizeUrl,
  getJiraAuthorizeUrl,
  getLinearAuthorizeUrl,
  getNotionAuthorizeUrl,
  listAgentDevices,
  listConnectors,
  listExtensionDevices,
  revokeAgentDevice,
  revokeExtensionDevice,
  type AgentDeviceDetail,
  type ConnectorStatus,
  type ExtensionDeviceDetail,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

type TileId = "agent" | string;

type TileMeta = {
  id: TileId;
  label: string;
  blurb: string;
  logo: string;
  logoClass?: string;
};

const SERVICE_META: Record<string, Omit<TileMeta, "id">> = {
  github: {
    label: "GitHub",
    blurb: "Authorize GitHub to index remote repositories from Projects.",
    logo: "/connectors/github.svg",
  },
  chatgpt: {
    label: "ChatGPT",
    blurb: "Pair the Kontxt extension for project-aware ChatGPT answers.",
    logo: "/connectors/chatgpt.svg",
  },
  claude: {
    label: "Claude",
    blurb: "Pair the Kontxt extension for project-aware Claude answers.",
    logo: "/connectors/claude.svg",
  },
  "claude-code": {
    label: "Claude Code",
    blurb: "Pair the Claude Code CLI hook so sessions start with indexed project context.",
    logo: "/connectors/claude.svg",
  },
  jira: {
    label: "Jira",
    blurb: "Connect Atlassian, then link a board on Projects and Sync so chat can cite tickets.",
    logo: "/connectors/jira.svg",
  },
  notion: {
    label: "Notion",
    blurb: "Index Notion pages so GPT can answer from your docs, not just code.",
    logo: "/connectors/notion.svg",
  },
  elasticsearch: {
    label: "Elasticsearch",
    blurb: "Search and filter events — timeouts, errors, and patterns across your indexes (Kibana for charts).",
    logo: "/connectors/elasticsearch.svg",
  },
  splunk: {
    label: "Splunk",
    blurb: "Investigate and correlate machine data — why a request failed at a point in time.",
    logo: "/connectors/splunk.svg",
  },
  grafana: {
    label: "Grafana",
    blurb: "Live Prometheus metrics via Grafana + project-scoped alert webhooks.",
    logo: "/connectors/grafana.svg",
  },
  linear: {
    label: "Linear",
    blurb: "Connect Linear so chat can cite issues from your team workspace.",
    logo: "/logo.png",
  },
  sentry: {
    label: "Sentry",
    blurb: "Surface production errors with code symbols.",
    logo: "/connectors/sentry.svg",
  },
  cursor: {
    label: "Cursor",
    blurb: "Compile context-aware prompts from your indexed codebase.",
    logo: "/connectors/cursor.svg",
    logoClass: "text-[#111]",
  },
};

function StatusPill({
  state,
}: {
  state: "online" | "offline" | "connected" | "available" | "soon";
}) {
  const map = {
    online: { cls: "badge-emerald", label: "Online" },
    offline: { cls: "badge-amber", label: "Offline" },
    connected: { cls: "badge-emerald", label: "Connected" },
    available: { cls: "badge-muted", label: "Available" },
    soon: { cls: "badge-soon", label: "Soon" },
  } as const;
  const m = map[state];
  return (
    <span className={cn(m.cls, "shrink-0 text-[10px]")}>
      {(state === "online" || state === "connected") && <Check className="mr-0.5 h-2.5 w-2.5" />}
      {m.label}
    </span>
  );
}

/** Always white tile so dark brand marks stay visible in dark mode */
function LogoMark({
  src,
  alt,
  className,
  large,
}: {
  src: string;
  alt: string;
  className?: string;
  large?: boolean;
}) {
  return (
    <div
      className={cn(
        "flex shrink-0 items-center justify-center rounded-[12px] bg-white ring-1 ring-black/5",
        "shadow-[0_1px_2px_rgb(0_0_0/0.12),0_8px_20px_rgb(0_0_0/0.18)]",
        large ? "h-14 w-14" : "h-12 w-12",
        className,
      )}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={src}
        alt={alt}
        className={cn("object-contain", large ? "h-8 w-8" : "h-7 w-7")}
        loading="lazy"
        decoding="async"
      />
    </div>
  );
}

function ConnectorTile({
  logo,
  label,
  status,
  logoClass,
  onClick,
  dimmed,
}: {
  logo: string;
  label: string;
  status: "online" | "offline" | "connected" | "available" | "soon";
  logoClass?: string;
  onClick: () => void;
  dimmed?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      data-dimmed={dimmed ? "true" : undefined}
      data-status={status}
      className="connector-tile light-edge group"
    >
      <div className="absolute inset-x-2.5 top-2.5 z-[1] flex justify-end">
        <StatusPill state={status} />
      </div>
      <div className="relative z-[1]">
        <LogoMark src={logo} alt={label} className={logoClass} />
      </div>
      <div className="relative z-[1] space-y-0.5 px-1">
        <p className="text-[13.5px] font-semibold tracking-[-0.02em] text-ink">{label}</p>
        <p className="text-[11px] text-ink-faint opacity-0 transition-opacity duration-150 group-hover:opacity-100">
          Manage
        </p>
      </div>
    </button>
  );
}

function AgentDetail({
  accessToken,
  devices,
  onChanged,
}: {
  accessToken: string;
  devices: AgentDeviceDetail[];
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pairingCode, setPairingCode] = useState<string | null>(null);
  const [pairingExpires, setPairingExpires] = useState<string | null>(null);

  const generateCode = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await createPairingCode(accessToken);
      setPairingCode(result.code);
      setPairingExpires(new Date(result.expires_at).toLocaleTimeString());
    } catch (err) {
      setError(formatApiError(err, "Could not create pairing code"));
    } finally {
      setBusy(false);
    }
  };

  const removeDevice = async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      await revokeAgentDevice(accessToken, id);
      onChanged();
    } catch (err) {
      setError(formatApiError(err, "Failed to remove computer"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      {error && <p className="text-xs text-red-700">{error}</p>}

      <div className="rounded-xl border border-line bg-elevated/50 p-4">
        <p className="mb-3 text-[11px] font-medium uppercase tracking-[0.06em] text-ink-faint">
          Download
        </p>
        <AgentDownload compact />
      </div>

      <div className="rounded-xl border border-line bg-elevated/50 p-4">
        <p className="mb-3 text-[11px] font-medium uppercase tracking-[0.06em] text-ink-faint">
          Pair computer
        </p>
        <Button variant="primary" size="sm" onClick={() => void generateCode()} disabled={busy}>
          Generate pairing code
        </Button>
        {pairingCode && (
          <div className="mt-4 rounded-xl border border-brand/20 bg-brand-soft/80 p-4 text-center">
            <p className="text-[11px] font-medium text-ink-muted">Enter in Kontxt Agent</p>
            <p className="mt-2 text-3xl font-bold tracking-[0.22em] text-brand tabular-nums">
              {pairingCode}
            </p>
            {pairingExpires && (
              <p className="mt-2 text-[11px] text-ink-faint">Expires at {pairingExpires}</p>
            )}
          </div>
        )}
      </div>

      {devices.length > 0 && (
        <div className="space-y-2">
          <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-ink-faint">
            Paired computers
          </p>
          {devices.map((device) => (
            <div
              key={device.id}
              className="flex items-center justify-between gap-3 rounded-xl border border-line bg-surface px-3.5 py-3 shadow-card"
            >
              <div className="min-w-0">
                <p className="truncate text-[13px] font-medium text-ink">
                  {device.hostname || device.name}
                </p>
                <p className="mt-0.5 flex items-center gap-1.5 text-[11px] text-ink-faint">
                  {device.is_online ? (
                    <>
                      <span className="dot-online scale-75" /> Online
                    </>
                  ) : (
                    <>
                      <span className="dot-offline" /> Offline
                    </>
                  )}
                  {device.agent_version ? ` · v${device.agent_version}` : ""}
                </p>
              </div>
              {!device.is_online && (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  onClick={() => void removeDevice(device.id)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              )}
            </div>
          ))}
          <Link href="/app/projects" className="inline-flex text-[13px] font-medium text-brand">
            Index repositories in Projects →
          </Link>
        </div>
      )}
    </div>
  );
}

function ExtensionDetail({
  provider,
  label,
  accessToken,
}: {
  provider: "chatgpt" | "claude" | "claude-code";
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
      /* ignore */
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
    <div className="space-y-4">
      {error && <p className="text-xs text-red-700">{error}</p>}
      {paired ? (
        <>
          <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/10 px-3 py-2.5">
            <p className="text-[12px] text-emerald-800 dark:text-emerald-300">
              Paired — {devices[0].name}
              {devices[0].is_online ? " · online" : " · offline"}
            </p>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void disconnect()} disabled={busy}>
            Disconnect
          </Button>
        </>
      ) : code ? (
        <>
          <p className="text-[12px] text-ink-muted">
            {provider === "claude-code"
              ? "Open Prism Agent → Claude Code, and enter this code:"
              : "Enter this code in the Kontxt extension:"}
          </p>
          <div className="rounded-xl border border-line bg-elevated px-3 py-3 text-center font-mono text-xl tracking-[0.2em] text-brand shadow-card">
            {code}
          </div>
          <p className="text-[11px] text-ink-faint">Expires at {expiresAt}</p>
          <Button variant="ghost" size="sm" onClick={() => void refreshDevices()}>
            Refresh status
          </Button>
        </>
      ) : (
        <Button variant="primary" size="sm" onClick={() => void generateCode()} disabled={busy}>
          {busy ? "Generating…" : `Connect ${label}`}
        </Button>
      )}
    </div>
  );
}

export default function ConnectionsPage() {
  const { user } = useAuth();
  const isAdmin = user?.team?.role === "owner" || user?.team?.role === "admin" || !user?.team;
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [connectors, setConnectors] = useState<ConnectorStatus[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [active, setActive] = useState<TileId | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) {
      setLoading(false);
      setError("Sign in again to load connections.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [c, d] = await Promise.all([
        listConnectors(accessToken),
        listAgentDevices(accessToken),
      ]);
      setConnectors(c);
      setDevices(d);
    } catch (err) {
      setError(formatApiError(err, "Failed to load connections"));
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
    if (!accessToken) return;
    const id = setInterval(() => {
      void listAgentDevices(accessToken)
        .then(setDevices)
        .catch(() => undefined);
    }, 8000);
    return () => clearInterval(id);
  }, [load, accessToken]);

  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setActive(null);
    };
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = prev;
      window.removeEventListener("keydown", onKey);
    };
  }, [active]);

  const onlineCount = devices.filter((d) => d.is_online).length;
  const connectedServices = connectors.filter((c) => c.connected).length;

  const agentStatus = useMemo(() => {
    if (onlineCount > 0) return "online" as const;
    if (devices.length > 0) return "offline" as const;
    return "available" as const;
  }, [onlineCount, devices.length]);

  const tiles = useMemo(() => {
    const agentTile: TileMeta & { status: typeof agentStatus } = {
      id: "agent",
      label: "Desktop Agent",
      blurb: user?.team && !isAdmin
        ? "Pair your device to enable local overlay indexing for team projects."
        : "Install and pair Kontxt Agent for local indexing & WIP sync.",
      logo: "/logo.png",
      status: agentStatus,
    };

    const serviceTiles = connectors.map((c) => {
      const meta = SERVICE_META[c.provider] ?? {
        label: c.provider,
        blurb: "Integration",
        logo: "/logo.png",
      };
      const status =
        c.connected
          ? ("connected" as const)
          : c.configured
            ? ("available" as const)
            : ("soon" as const);
      return { id: c.provider, ...meta, status, connector: c };
    });

    return { agentTile, serviceTiles };
  }, [agentStatus, connectors, isAdmin, user?.team]);

  const activeConnector = connectors.find((c) => c.provider === active);

  const connectGitHub = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      window.location.href = await getGitHubAuthorizeUrl(accessToken);
    } catch (err) {
      setError(formatApiError(err, "GitHub connect failed"));
      setBusy(false);
    }
  };

  const disconnectGh = async () => {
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
      window.location.href = await getJiraAuthorizeUrl(accessToken);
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

  const connectNotion = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      window.location.href = await getNotionAuthorizeUrl(accessToken);
    } catch (err) {
      setError(formatApiError(err, "Notion connect failed"));
      setBusy(false);
    }
  };

  const disconnectNotionAccount = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await disconnectNotion(accessToken);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  const connectLinear = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      window.location.href = await getLinearAuthorizeUrl(accessToken);
    } catch (err) {
      setError(formatApiError(err, "Linear connect failed"));
      setBusy(false);
    }
  };

  const disconnectLinearAccount = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await disconnectLinear(accessToken);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  const disconnectElasticsearchAccount = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await disconnectElasticsearch(accessToken);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  const disconnectSplunkAccount = async () => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await disconnectSplunk(accessToken);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  const disconnectGrafanaAccount = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      await disconnectGrafana(accessToken);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setBusy(false);
    }
  };

  const activeMeta =
    active === "agent"
      ? tiles.agentTile
      : tiles.serviceTiles.find((t) => t.id === active) ?? null;

  return (
    <Container className="relative py-8 sm:py-10">
      <div
        className="pointer-events-none absolute inset-x-0 top-0 h-56 opacity-80"
        style={{
          background:
            "radial-gradient(ellipse 60% 70% at 20% 0%, rgb(var(--brand) / 0.1), transparent 70%)",
        }}
      />

      <header className="relative flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-xl space-y-2">
          <h1 className="text-[26px] font-semibold tracking-[-0.035em] text-ink sm:text-[28px]">
            Connections
          </h1>
          <p className="text-[14px] leading-relaxed text-ink-muted">
            Pick a connector. Expand it to connect, pair, or disconnect — indexing stays in
            Projects.
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
          Refresh
        </Button>
      </header>

      {!loading && (
        <div className="relative mt-6 flex flex-wrap gap-2">
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[12px] font-medium shadow-card",
              onlineCount > 0
                ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                : "border-line bg-surface text-ink-muted",
            )}
          >
            {onlineCount > 0 && <span className="dot-online scale-[0.65]" />}
            {onlineCount > 0
              ? `${onlineCount} agent online`
              : devices.length
                ? "Agent offline"
                : "No agent"}
          </span>
          <span className="inline-flex items-center rounded-lg border border-line bg-surface px-2.5 py-1 text-[12px] font-medium text-ink-muted shadow-card">
            {connectedServices} services connected
          </span>
        </div>
      )}

      {error && (
        <div className="relative mt-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 dark:border-red-500/30 dark:bg-red-500/10">
          <p className="text-sm text-red-700 dark:text-red-300">{error}</p>
        </div>
      )}

      {loading ? (
        <div className="relative mt-8 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {[0, 1, 2, 3, 4, 5, 6].map((i) => (
            <div key={i} className="skeleton aspect-[1.05] rounded-xl" />
          ))}
        </div>
      ) : (
        <div className="relative mt-8">
          <div className="mb-3 flex items-baseline justify-between gap-3">
            <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
              Connectors
            </p>
            <p className="text-[12px] text-ink-faint">{1 + tiles.serviceTiles.length} available</p>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
            <ConnectorTile
              logo={tiles.agentTile.logo}
              label={tiles.agentTile.label}
              status={tiles.agentTile.status}
              onClick={() => setActive("agent")}
              dimmed={!!active && active !== "agent"}
            />
            {tiles.serviceTiles.map((tile) => (
              <ConnectorTile
                key={tile.id}
                logo={tile.logo}
                label={tile.label}
                status={tile.status}
                logoClass={tile.logoClass}
                onClick={() => setActive(tile.id)}
                dimmed={!!active && active !== tile.id}
              />
            ))}
          </div>

          {active && activeMeta && (
            <div className="connector-dialog-backdrop fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-8">
              <button
                type="button"
                aria-label="Close"
                className="absolute inset-0 bg-ink/50"
                onClick={() => setActive(null)}
              />

              <div
                role="dialog"
                aria-modal="true"
                aria-labelledby="connector-dialog-title"
                className="connector-dialog-panel relative z-10 flex max-h-[min(86vh,720px)] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-line bg-surface shadow-float light-edge"
              >
                <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4 sm:px-6">
                  <div className="flex items-center gap-3">
                    <LogoMark src={activeMeta.logo} alt={activeMeta.label} large />
                    <div>
                      <h2
                        id="connector-dialog-title"
                        className="text-[17px] font-semibold tracking-[-0.02em] text-ink"
                      >
                        {activeMeta.label}
                      </h2>
                      <p className="mt-0.5 max-w-xs text-[12.5px] leading-relaxed text-ink-muted">
                        {activeMeta.blurb}
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setActive(null)}
                    className="ix-press rounded-lg p-2 text-ink-faint transition hover:bg-elevated hover:text-ink"
                    aria-label="Close panel"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div className="overflow-y-auto px-5 py-5 sm:px-6">
                  {active === "agent" && accessToken ? (
                    <AgentDetail
                      accessToken={accessToken}
                      devices={devices}
                      onChanged={load}
                    />
                  ) : active === "github" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.configured && (
                        <p className="text-[13px] text-ink-muted">
                          Add GitHub OAuth credentials to the backend{" "}
                          <code className="font-mono">.env</code>.
                        </p>
                      )}
                      {activeConnector.configured && !activeConnector.connected && (
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void connectGitHub()}
                          disabled={busy}
                        >
                          Connect GitHub
                        </Button>
                      )}
                      {activeConnector.connected && (
                        <div className="flex flex-wrap gap-2">
                          {activeConnector.login && (
                            <span className="badge-muted">@{activeConnector.login}</span>
                          )}
                          <Link
                            href="/app/projects?source=github"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Index repos in Projects
                          </Link>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void disconnectGh()}
                            disabled={busy}
                          >
                            Disconnect
                          </Button>
                        </div>
                      )}
                        </>
                      )}
                    </div>
                  ) : active === "jira" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.connected && activeConnector.configured && (
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void connectJira()}
                          disabled={busy}
                        >
                          Connect Jira
                        </Button>
                      )}
                      {activeConnector.connected && (
                        <div className="space-y-3">
                          <p className="text-[13px] leading-relaxed text-ink-soft">
                            Account connected. Next: open a project, use{" "}
                            <span className="font-medium text-ink">Jira board</span> to link a
                            board, then press <span className="font-medium text-ink">Sync</span>.
                          </p>
                          <div className="flex flex-wrap gap-2">
                            <Link
                              href="/app/projects"
                              className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                            >
                              Link board on Projects
                            </Link>
                            <Link
                              href="/app/connections/jira"
                              className="inline-flex h-9 items-center rounded-lg border border-line bg-elevated px-4 text-[13px] font-medium text-ink shadow-card"
                            >
                              Manage sites
                            </Link>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => void disconnectJiraAccount()}
                              disabled={busy}
                            >
                              Disconnect
                            </Button>
                          </div>
                        </div>
                      )}
                      {!activeConnector.configured && (
                        <p className="text-[13px] text-ink-muted">Coming soon / not configured.</p>
                      )}
                        </>
                      )}
                    </div>
                  ) : active === "notion" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.connected && activeConnector.configured && (
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void connectNotion()}
                          disabled={busy}
                        >
                          Connect Notion
                        </Button>
                      )}
                      {activeConnector.connected && (
                        <div className="flex flex-wrap gap-2">
                          {activeConnector.login && (
                            <span className="badge-muted">{activeConnector.login}</span>
                          )}
                          <Link
                            href="/app/connections/notion"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Manage pages
                          </Link>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void disconnectNotionAccount()}
                            disabled={busy}
                          >
                            Disconnect
                          </Button>
                        </div>
                      )}
                      {!activeConnector.configured && (
                        <p className="text-[13px] text-ink-muted">Coming soon / not configured.</p>
                      )}
                        </>
                      )}
                    </div>
                  ) : active === "elasticsearch" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.connected && (
                        <div className="space-y-3">
                          <p className="text-[13px] text-ink-muted">
                            Connect with your cluster URL and API key. Bind an index pattern from the
                            manage page so Prism can query logs for incidents.
                          </p>
                          <Link
                            href="/app/connections/elasticsearch"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Connect Elasticsearch
                          </Link>
                        </div>
                      )}
                      {activeConnector.connected && (
                        <div className="flex flex-wrap gap-2">
                          {activeConnector.login && (
                            <span className="badge-muted">{activeConnector.login}</span>
                          )}
                          <Link
                            href="/app/connections/elasticsearch"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Manage indices
                          </Link>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void disconnectElasticsearchAccount()}
                            disabled={busy}
                          >
                            Disconnect
                          </Button>
                        </div>
                      )}
                        </>
                      )}
                    </div>
                  ) : active === "splunk" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.connected && (
                        <div className="space-y-3">
                          <p className="text-[13px] text-ink-muted">
                            Connect with your Splunk management URL and token. Bind an index from the
                            manage page so Prism can query logs for incidents.
                          </p>
                          <Link
                            href="/app/connections/splunk"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Connect Splunk
                          </Link>
                        </div>
                      )}
                      {activeConnector.connected && (
                        <div className="flex flex-wrap gap-2">
                          {activeConnector.login && (
                            <span className="badge-muted">{activeConnector.login}</span>
                          )}
                          <Link
                            href="/app/connections/splunk"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Manage indexes
                          </Link>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void disconnectSplunkAccount()}
                            disabled={busy}
                          >
                            Disconnect
                          </Button>
                        </div>
                      )}
                        </>
                      )}
                    </div>
                  ) : active === "grafana" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.connected && (
                        <div className="space-y-3">
                          <p className="text-[13px] text-ink-muted">
                            Connect with a Grafana URL and service account token for live
                            Prometheus queries, bind a datasource to a project, and point alert
                            contact points at the project-scoped webhook.
                          </p>
                          <Link
                            href="/app/connections/grafana"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Connect Grafana
                          </Link>
                        </div>
                      )}
                      {activeConnector.connected && (
                        <div className="flex flex-wrap gap-2">
                          {activeConnector.login && (
                            <span className="badge-muted">
                              {activeConnector.login}
                              {activeConnector.mode === "webhook" ? " · webhook" : ""}
                            </span>
                          )}
                          <Link
                            href="/app/connections/grafana"
                            className="inline-flex h-9 items-center rounded-lg bg-brand px-4 text-[13px] font-medium text-white shadow-btn"
                          >
                            Manage Grafana
                          </Link>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void disconnectGrafanaAccount()}
                            disabled={busy}
                          >
                            Disconnect
                          </Button>
                        </div>
                      )}
                        </>
                      )}
                    </div>
                  ) : active === "linear" && activeConnector ? (
                    <div className="space-y-4">
                      {activeConnector.connected && !isAdmin ? (
                        <p className="rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-soft">
                          Connected by your team admin · Ready to use
                        </p>
                      ) : (
                        <>
                      {!activeConnector.connected && activeConnector.configured && (
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() => void connectLinear()}
                          disabled={busy}
                        >
                          Connect Linear
                        </Button>
                      )}
                      {activeConnector.connected && (
                        <div className="flex flex-wrap gap-2">
                          {activeConnector.login && (
                            <span className="badge-muted">{activeConnector.login}</span>
                          )}
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void disconnectLinearAccount()}
                            disabled={busy}
                          >
                            Disconnect
                          </Button>
                        </div>
                      )}
                      {!activeConnector.configured && (
                        <p className="text-[13px] text-ink-muted">Coming soon / not configured.</p>
                      )}
                        </>
                      )}
                    </div>
                  ) : (active === "chatgpt" || active === "claude" || active === "claude-code") &&
                    accessToken ? (
                    <ExtensionDetail
                      provider={active}
                      label={activeMeta.label}
                      accessToken={accessToken}
                    />
                  ) : (
                    <p className="text-[13px] text-ink-muted">
                      This connector is coming in a future release.
                    </p>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </Container>
  );
}
