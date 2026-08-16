"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  connectElasticsearch,
  createProjectBinding,
  disconnectElasticsearch,
  formatApiError,
  listElasticsearchIndices,
  listProjects,
  testElasticsearch,
  type ElasticsearchIndex,
  type Project,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

export default function ElasticsearchConnectionsPage() {
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [url, setUrl] = useState("http://localhost:9200");
  const [apiKey, setApiKey] = useState("");
  const [verifyTls, setVerifyTls] = useState(true);
  const [kibanaUrl, setKibanaUrl] = useState("");
  const [indices, setIndices] = useState<ElasticsearchIndex[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedIndex, setSelectedIndex] = useState<string>("");
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [clusterName, setClusterName] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const loadConnected = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [idx, proj] = await Promise.all([
        listElasticsearchIndices(accessToken),
        listProjects(accessToken),
      ]);
      setIndices(idx);
      setProjects(proj);
      setConnected(true);
      if (!selectedIndex && idx[0]) setSelectedIndex(idx[0].name);
      if (!selectedProjectId && proj[0]) setSelectedProjectId(proj[0].id);
    } catch {
      setConnected(false);
      setIndices([]);
    } finally {
      setLoading(false);
    }
  }, [accessToken, selectedIndex, selectedProjectId]);

  useEffect(() => {
    void loadConnected();
  }, [loadConnected]);

  const onTest = async () => {
    if (!accessToken) return;
    setError(null);
    setMessage(null);
    setLoading(true);
    try {
      const res = await testElasticsearch(accessToken, {
        url,
        api_key: apiKey,
        verify_tls: verifyTls,
      });
      setMessage(`Reachable: ${res.cluster_name ?? "cluster"}${res.version ? ` (v${res.version})` : ""}`);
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
      const res = await connectElasticsearch(accessToken, {
        url,
        api_key: apiKey,
        verify_tls: verifyTls,
      });
      setClusterName(res.login ?? res.cluster_identity ?? null);
      setApiKey("");
      setMessage("Connected. Choose an index pattern and bind it to a project.");
      await loadConnected();
    } catch (err) {
      setError(formatApiError(err, "Connect failed"));
    } finally {
      setLoading(false);
    }
  };

  const onDisconnect = async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      await disconnectElasticsearch(accessToken);
      setConnected(false);
      setIndices([]);
      setClusterName(null);
      setMessage("Disconnected.");
    } catch (err) {
      setError(formatApiError(err, "Disconnect failed"));
    } finally {
      setLoading(false);
    }
  };

  const onBind = async () => {
    if (!accessToken || !selectedIndex || !selectedProjectId) return;
    setLoading(true);
    setError(null);
    setMessage(null);
    try {
      const host = (() => {
        try {
          return new URL(url).host.slice(0, 128);
        } catch {
          return url.slice(0, 128);
        }
      })();
      await createProjectBinding(accessToken, selectedProjectId, {
        provider: "elasticsearch",
        external_workspace_id: host || "elasticsearch",
        external_resource_id: selectedIndex,
        site_url: kibanaUrl || undefined,
        kibana_url: kibanaUrl || undefined,
        min_level: "error",
      });
      setMessage(`Bound ${selectedIndex} to project. Digest sync queued.`);
    } catch (err) {
      setError(formatApiError(err, "Bind failed"));
    } finally {
      setLoading(false);
    }
  };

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
        title="Elasticsearch"
        description="Connect a cluster, pick an index pattern, and bind it to a Prism project for live log context."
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
          <h2 className="text-sm font-medium text-ink-soft">Connect cluster</h2>
          <p className="text-[12px] text-ink-muted">
            Prism API runs in Docker. <code className="font-mono">localhost</code> is rewritten to{" "}
            <code className="font-mono">host.docker.internal</code> automatically. Paste the encoded
            API key from{" "}
            <code className="font-mono">Authorization: ApiKey …</code> (with or without the{" "}
            <code className="font-mono">ApiKey</code> prefix), or{" "}
            <code className="font-mono">elastic:YOUR_PASSWORD</code> for Basic auth.
          </p>
          <label className="block space-y-1.5">
            <span className="text-xs text-ink-muted">Cluster URL</span>
            <input
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="http://localhost:9200"
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-xs text-ink-muted">API key or username:password</span>
            <input
              type="password"
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="ApiKey c1gz…==  or  elastic:password"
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
          </div>
        </section>
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-3">
            <span className="badge-emerald">{clusterName ?? "Connected"}</span>
            <Button variant="ghost" size="sm" onClick={() => void loadConnected()} disabled={loading}>
              <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} />
              Refresh indices
            </Button>
            <Button variant="ghost" size="sm" onClick={() => void onDisconnect()} disabled={loading}>
              Disconnect
            </Button>
          </div>

          <section className="rounded-xl border border-line bg-surface">
            <div className="border-b border-line px-5 py-4">
              <h2 className="text-sm font-medium text-ink-soft">Indices</h2>
              <p className="mt-1 text-xs text-ink-muted">{indices.length} visible (system indices hidden)</p>
            </div>
            <ul className="max-h-64 overflow-y-auto">
              {indices.map((idx) => (
                <li key={idx.name}>
                  <button
                    type="button"
                    onClick={() => setSelectedIndex(idx.name)}
                    className={cn(
                      "flex w-full items-center justify-between border-b border-line px-5 py-3 text-left last:border-0",
                      selectedIndex === idx.name ? "bg-surface-muted" : "hover:bg-surface-muted/60",
                    )}
                  >
                    <span className="font-mono text-sm text-ink">{idx.name}</span>
                    <span className="text-xs text-ink-muted">{idx.docs.toLocaleString()} docs</span>
                  </button>
                </li>
              ))}
              {!loading && indices.length === 0 && (
                <li className="px-5 py-8 text-center text-sm text-ink-muted">No indices found.</li>
              )}
            </ul>
          </section>

          <section className="space-y-4 rounded-xl border border-line bg-surface p-5">
            <h2 className="text-sm font-medium text-ink-soft">Bind to project</h2>
            <label className="block space-y-1.5">
              <span className="text-xs text-ink-muted">Index pattern</span>
              <input
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm text-ink"
                value={selectedIndex}
                onChange={(e) => setSelectedIndex(e.target.value)}
                placeholder="logs-app-*"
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
              <span className="text-xs text-ink-muted">Kibana URL (optional)</span>
              <input
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                value={kibanaUrl}
                onChange={(e) => setKibanaUrl(e.target.value)}
                placeholder="https://kibana.example.com"
              />
            </label>
            <Button
              variant="primary"
              size="sm"
              onClick={() => void onBind()}
              disabled={loading || !selectedIndex || !selectedProjectId}
            >
              Bind index to project
            </Button>
          </section>
        </div>
      )}
    </Container>
  );
}
