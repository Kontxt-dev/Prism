"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  connectGrafana,
  createProjectBinding,
  disconnectGrafana,
  formatApiError,
  listConnectors,
  listGrafanaDashboards,
  listGrafanaDatasources,
  listProjects,
  testGrafana,
  type GrafanaDashboard,
  type GrafanaDatasource,
  type Project,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

function displayInstanceUrl(raw: string | null | undefined, fallback: string): string {
  if (!raw) return fallback;
  try {
    const u = new URL(raw);
    if (u.hostname === "host.docker.internal") {
      u.hostname = "localhost";
    }
    return u.toString().replace(/\/$/, "");
  } catch {
    return raw;
  }
}

function workspaceHostFromUrl(raw: string, fallback = "grafana"): string {
  try {
    return new URL(raw).host.slice(0, 128) || fallback;
  } catch {
    return (raw || fallback).slice(0, 128);
  }
}

export default function GrafanaConnectionsPage() {
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [url, setUrl] = useState("http://localhost:3001");
  const [apiToken, setApiToken] = useState("");
  const [verifyTls, setVerifyTls] = useState(true);
  const [datasources, setDatasources] = useState<GrafanaDatasource[]>([]);
  const [dashboards, setDashboards] = useState<GrafanaDashboard[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedDs, setSelectedDs] = useState("");
  const [selectedDashboard, setSelectedDashboard] = useState("");
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [defaultPromql, setDefaultPromql] = useState("");
  const [orgName, setOrgName] = useState<string | null>(null);
  const [mode, setMode] = useState<"api" | "webhook" | null>(null);
  const [boundHost, setBoundHost] = useState<string>("grafana");
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const apiBase = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

  const loadConnected = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [connectors, proj] = await Promise.all([
        listConnectors(accessToken),
        listProjects(accessToken),
      ]);
      const status = connectors.find((c) => c.provider === "grafana");
      setProjects(proj);
      setSelectedProjectId((prev) => prev || proj[0]?.id || "");

      if (!status?.connected) {
        setConnected(false);
        setMode(null);
        setDatasources([]);
        setDashboards([]);
        setOrgName(null);
        return;
      }

      setConnected(true);
      setOrgName(status.login ?? null);
      const nextMode = status.mode === "webhook" ? "webhook" : "api";
      setMode(nextMode);
      if (status.instance_url) {
        setUrl(displayInstanceUrl(status.instance_url, "http://localhost:3001"));
        setBoundHost(workspaceHostFromUrl(status.instance_url));
      }

      if (nextMode === "webhook") {
        setDatasources([]);
        setDashboards([]);
        return;
      }

      try {
        const [ds, dash] = await Promise.all([
          listGrafanaDatasources(accessToken),
          listGrafanaDashboards(accessToken),
        ]);
        setDatasources(ds);
        setDashboards(dash);
        setSelectedDs((prev) => prev || ds.find((d) => d.is_default)?.uid || ds[0]?.uid || "");
        setSelectedDashboard((prev) => prev || dash[0]?.uid || "");
      } catch (err) {
        setDatasources([]);
        setDashboards([]);
        setError(formatApiError(err, "Connected, but failed to list Grafana resources"));
      }
    } catch {
      setConnected(false);
      setMode(null);
      setDatasources([]);
      setDashboards([]);
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void loadConnected();
  }, [loadConnected]);

  const onTest = async () => {
    if (!accessToken) return;
    setError(null);
    setMessage(null);
    setLoading(true);
    try {
      const res = await testGrafana(accessToken, {
        url,
        api_token: apiToken,
        verify_tls: verifyTls,
      });
      setMessage(
        `Reachable: ${res.org_name ?? "grafana"}${res.version ? ` (v${res.version})` : ""}`,
      );
    } catch (err) {
      setError(formatApiError(err, "Test connection failed"));
    } finally {
      setLoading(false);
    }
  };

  const onConnect = async () => {
    if (!accessToken) return;
    setError(null);
    setMessage(null);
    setLoading(true);
    try {
      const res = await connectGrafana(accessToken, {
        url,
        api_token: apiToken,
        verify_tls: verifyTls,
      });
      setOrgName(res.login ?? res.instance_identity ?? "Connected");
      setMode(res.mode === "webhook" ? "webhook" : "api");
      if (res.instance_identity) setBoundHost(res.instance_identity.slice(0, 128));
      setApiToken("");
      setMessage("Connected. Bind a Prometheus datasource to a Prism project.");
      await loadConnected();
    } catch (err) {
      setError(formatApiError(err, "Connect failed"));
    } finally {
      setLoading(false);
    }
  };

  const onConnectWebhookOnly = async () => {
    if (!accessToken) return;
    setError(null);
    setMessage(null);
    setLoading(true);
    try {
      const res = await connectGrafana(accessToken, { webhook_only: true });
      setOrgName(res.login ?? "webhook");
      setMode("webhook");
      setMessage("Webhook mode enabled. Point Grafana Alerting at the URLs below.");
      await loadConnected();
    } catch (err) {
      setError(formatApiError(err, "Webhook connect failed"));
    } finally {
      setLoading(false);
    }
  };

  const onDisconnect = async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      await disconnectGrafana(accessToken);
      setConnected(false);
      setMode(null);
      setDatasources([]);
      setDashboards([]);
      setOrgName(null);
      setMessage("Disconnected.");
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setLoading(false);
    }
  };

  const onBind = async () => {
    if (!accessToken || !selectedDs || !selectedProjectId) return;
    setLoading(true);
    setError(null);
    setMessage(null);
    try {
      const host = boundHost || workspaceHostFromUrl(url);
      const ds = datasources.find((d) => d.uid === selectedDs);
      const dash = dashboards.find((d) => d.uid === selectedDashboard);
      await createProjectBinding(accessToken, selectedProjectId, {
        provider: "grafana",
        external_workspace_id: host || "grafana",
        external_resource_id: selectedDs,
        site_url: dash?.url || url || undefined,
        external_meta: {
          datasource_uid: selectedDs,
          datasource_type: ds?.type,
          datasource_name: ds?.name,
          dashboard_uid: selectedDashboard || undefined,
          dashboard_url: dash?.url || undefined,
          default_promql: defaultPromql.trim() || undefined,
        },
      });
      setMessage(
        `Bound datasource “${ds?.name || selectedDs}” to project. Sync queued.`,
      );
    } catch (err) {
      setError(formatApiError(err, "Bind failed"));
    } finally {
      setLoading(false);
    }
  };

  const onBindAlerts = async () => {
    if (!accessToken || !selectedProjectId) return;
    setLoading(true);
    setError(null);
    setMessage(null);
    try {
      await createProjectBinding(accessToken, selectedProjectId, {
        provider: "grafana",
        external_workspace_id: boundHost || workspaceHostFromUrl(url) || "grafana",
        external_resource_id: "alerts",
        external_meta: { mode: "webhook" },
      });
      setMessage("Bound Grafana alerts webhook to project. Sync queued.");
    } catch (err) {
      setError(formatApiError(err, "Bind failed"));
    } finally {
      setLoading(false);
    }
  };

  const webhookProjectPath = selectedProjectId
    ? `${apiBase}/api/v1/webhooks/grafana/projects/${selectedProjectId}`
    : `${apiBase}/api/v1/webhooks/grafana`;

  return (
    <Container className="py-8">
      <Link
        href="/app/connections"
        className="mb-6 inline-flex items-center gap-2 text-sm text-ink-muted hover:text-ink-soft"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to connections
      </Link>

      <PageHeader
        title="Grafana"
        description="Connect Grafana for live Prometheus metrics and project-scoped alert webhooks."
      />

      {error && (
        <div className="mb-6 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </div>
      )}
      {message && (
        <div className="mb-6 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">
          {message}
        </div>
      )}

      {!connected ? (
        <section className="space-y-4 rounded-xl border border-line bg-surface p-5">
          <h2 className="text-sm font-medium text-ink-soft">Connect Grafana</h2>
          <p className="text-[12px] text-ink-muted">
            Use your Grafana base URL (UI port, e.g.{" "}
            <code className="font-mono">:3001</code>) and a{" "}
            <strong>service account token</strong> with Viewer (or Editor) access. Prism
            rewrites <code className="font-mono">localhost</code> to{" "}
            <code className="font-mono">host.docker.internal</code> in Docker.
          </p>
          <label className="block space-y-1.5">
            <span className="text-xs text-ink-muted">Grafana URL</span>
            <input
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="http://localhost:3001"
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-xs text-ink-muted">Service account token</span>
            <input
              type="password"
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              value={apiToken}
              onChange={(e) => setApiToken(e.target.value)}
              placeholder="glsa_…"
            />
          </label>
          <label className="flex items-center gap-2 text-sm text-ink-muted">
            <input
              type="checkbox"
              checked={verifyTls}
              onChange={(e) => setVerifyTls(e.target.checked)}
            />
            Verify TLS certificates
          </label>
          <div className="flex flex-wrap gap-2">
            <Button variant="ghost" size="sm" onClick={() => void onTest()} disabled={loading}>
              Test connection
            </Button>
            <Button variant="primary" size="sm" onClick={() => void onConnect()} disabled={loading}>
              Connect
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => void onConnectWebhookOnly()}
              disabled={loading}
            >
              Webhooks only
            </Button>
          </div>
        </section>
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-3">
            <span className="badge-emerald">
              {orgName ?? "Connected"}
              {mode === "webhook" ? " · webhook" : ""}
            </span>
            <Button variant="ghost" size="sm" onClick={() => void loadConnected()} disabled={loading}>
              <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} />
              Refresh
            </Button>
            <Button variant="ghost" size="sm" onClick={() => void onDisconnect()} disabled={loading}>
              Disconnect
            </Button>
          </div>

          {mode === "webhook" && (
            <section className="space-y-3 rounded-xl border border-line bg-surface p-5">
              <h2 className="text-sm font-medium text-ink-soft">API access not connected</h2>
              <p className="text-[13px] text-ink-muted">
                Alert webhooks work. Add a Grafana URL and service account token below to enable
                live Prometheus queries and datasource binding.
              </p>
              <label className="block space-y-1.5">
                <span className="text-xs text-ink-muted">Grafana URL</span>
                <input
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="http://localhost:3001"
                />
              </label>
              <label className="block space-y-1.5">
                <span className="text-xs text-ink-muted">Service account token</span>
                <input
                  type="password"
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                  value={apiToken}
                  onChange={(e) => setApiToken(e.target.value)}
                  placeholder="glsa_…"
                />
              </label>
              <div className="flex flex-wrap gap-2">
                <Button variant="ghost" size="sm" onClick={() => void onTest()} disabled={loading}>
                  Test connection
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => void onConnect()}
                  disabled={loading || !apiToken.trim()}
                >
                  Upgrade to API connect
                </Button>
              </div>
            </section>
          )}

          {mode === "api" && (
            <>
              <section className="rounded-xl border border-line bg-surface">
                <div className="border-b border-line px-5 py-4">
                  <h2 className="text-sm font-medium text-ink-soft">Datasources</h2>
                  <p className="mt-1 text-xs text-ink-muted">
                    Bind a Prometheus datasource for live latency/CPU/error queries.
                  </p>
                </div>
                <ul className="max-h-64 overflow-y-auto">
                  {datasources.map((ds) => (
                    <li key={ds.uid}>
                      <button
                        type="button"
                        onClick={() => setSelectedDs(ds.uid)}
                        className={cn(
                          "flex w-full items-center justify-between border-b border-line px-5 py-3 text-left last:border-0",
                          selectedDs === ds.uid ? "bg-surface-muted" : "hover:bg-surface-muted/60",
                        )}
                      >
                        <span className="text-sm text-ink">
                          {ds.name}{" "}
                          <span className="font-mono text-xs text-ink-muted">({ds.type})</span>
                        </span>
                        {ds.is_default && <span className="text-xs text-ink-muted">default</span>}
                      </button>
                    </li>
                  ))}
                  {!loading && datasources.length === 0 && (
                    <li className="px-5 py-8 text-center text-sm text-ink-muted">
                      No datasources found.
                    </li>
                  )}
                </ul>
              </section>

              <section className="space-y-4 rounded-xl border border-line bg-surface p-5">
                <h2 className="text-sm font-medium text-ink-soft">Bind datasource to project</h2>
                <label className="block space-y-1.5">
                  <span className="text-xs text-ink-muted">Datasource UID</span>
                  <input
                    className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm text-ink"
                    value={selectedDs}
                    onChange={(e) => setSelectedDs(e.target.value)}
                    placeholder="prometheus"
                  />
                </label>
                <label className="block space-y-1.5">
                  <span className="text-xs text-ink-muted">Prism project</span>
                  <select
                    className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                    value={selectedProjectId}
                    onChange={(e) => setSelectedProjectId(e.target.value)}
                  >
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block space-y-1.5">
                  <span className="text-xs text-ink-muted">Dashboard (optional deep-link)</span>
                  <select
                    className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                    value={selectedDashboard}
                    onChange={(e) => setSelectedDashboard(e.target.value)}
                  >
                    <option value="">None</option>
                    {dashboards.map((d) => (
                      <option key={d.uid} value={d.uid}>
                        {d.title}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block space-y-1.5">
                  <span className="text-xs text-ink-muted">Default PromQL (optional)</span>
                  <input
                    className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm text-ink"
                    value={defaultPromql}
                    onChange={(e) => setDefaultPromql(e.target.value)}
                    placeholder='histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le))'
                  />
                </label>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => void onBind()}
                  disabled={loading || !selectedDs || !selectedProjectId}
                >
                  Bind datasource to project
                </Button>
              </section>
            </>
          )}

          <section className="space-y-3 rounded-xl border border-line bg-surface p-5">
            <h2 className="text-sm font-medium text-ink-soft">Alert webhooks</h2>
            <p className="text-[13px] text-ink-muted">
              Point Grafana Alerting → Contact points → Webhook here. Set{" "}
              <code className="font-mono text-[12px]">GRAFANA_WEBHOOK_SECRET</code> on the API.
              Use the project-scoped URL to avoid fan-out to every bound project.
            </p>
            <label className="block space-y-1.5">
              <span className="text-xs text-ink-muted">Prism project (for scoped URL / bind)</span>
              <select
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                value={selectedProjectId}
                onChange={(e) => setSelectedProjectId(e.target.value)}
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="space-y-2 rounded-lg bg-elevated p-3 font-mono text-xs text-ink">
              <div>
                <span className="text-ink-muted">Project URL:</span> {webhookProjectPath}
              </div>
              <div>
                <span className="text-ink-muted">Shared URL:</span> {apiBase}/api/v1/webhooks/grafana
              </div>
              <div>
                <span className="text-ink-muted">Header:</span> Authorization: Bearer
                &lt;GRAFANA_WEBHOOK_SECRET&gt;
              </div>
              <div>
                <span className="text-ink-muted">Optional:</span> X-Prism-Project-Id:{" "}
                {selectedProjectId || "<uuid>"}
              </div>
            </div>
            {mode === "webhook" && (
              <Button
                variant="primary"
                size="sm"
                onClick={() => void onBindAlerts()}
                disabled={loading || !selectedProjectId}
              >
                Bind alerts webhook to project
              </Button>
            )}
          </section>
        </div>
      )}
    </Container>
  );
}
