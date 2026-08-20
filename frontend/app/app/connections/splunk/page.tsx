"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  connectSplunk,
  createProjectBinding,
  disconnectSplunk,
  formatApiError,
  listProjects,
  listSplunkIndexes,
  testSplunk,
  type Project,
  type SplunkIndex,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

export default function SplunkConnectionsPage() {
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [url, setUrl] = useState("https://localhost:8089");
  const [token, setToken] = useState("");
  const [verifyTls, setVerifyTls] = useState(true);
  const [sourcetype, setSourcetype] = useState("");
  const [indexes, setIndexes] = useState<SplunkIndex[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedIndex, setSelectedIndex] = useState<string>("");
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [serverName, setServerName] = useState<string | null>(null);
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
        listSplunkIndexes(accessToken),
        listProjects(accessToken),
      ]);
      setIndexes(idx);
      setProjects(proj);
      setConnected(true);
      if (!selectedIndex && idx[0]) setSelectedIndex(idx[0].name);
      if (!selectedProjectId && proj[0]) setSelectedProjectId(proj[0].id);
    } catch {
      setConnected(false);
      setIndexes([]);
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
      const res = await testSplunk(accessToken, {
        url,
        token,
        verify_tls: verifyTls,
      });
      setMessage(
        `Reachable: ${res.server_name ?? "splunk"}${res.version ? ` (v${res.version})` : ""}`,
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
      const res = await connectSplunk(accessToken, {
        url,
        token,
        verify_tls: verifyTls,
      });
      setServerName(res.login ?? res.instance_identity ?? "Connected");
      setConnected(true);
      setMessage("Connected.");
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
      await disconnectSplunk(accessToken);
      setConnected(false);
      setIndexes([]);
      setServerName(null);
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
        provider: "splunk",
        external_workspace_id: host || "splunk",
        external_resource_id: selectedIndex,
        sourcetype: sourcetype.trim() || undefined,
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
        title="Splunk"
        description="Connect management REST with a token, pick an index, and bind it to a Prism project for live log context."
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
          <h2 className="text-sm font-medium text-ink-soft">Connect Splunk</h2>
          <p className="text-[12px] text-ink-muted">
            Use the management port (default{" "}
            <code className="font-mono">:8089</code>), not HEC. Prism API runs in Docker;{" "}
            <code className="font-mono">localhost</code> is rewritten to{" "}
            <code className="font-mono">host.docker.internal</code> automatically. Paste a Splunk
            auth token (<code className="font-mono">Authorization: Splunk …</code>).
          </p>
          <label className="block space-y-1.5">
            <span className="text-xs text-ink-muted">Management URL</span>
            <input
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://localhost:8089"
            />
          </label>
          <label className="block space-y-1.5">
            <span className="text-xs text-ink-muted">Token</span>
            <input
              type="password"
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Splunk auth token"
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
            <span className="badge-emerald">{serverName ?? "Connected"}</span>
            <Button variant="ghost" size="sm" onClick={() => void loadConnected()} disabled={loading}>
              <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} />
              Refresh indexes
            </Button>
            <Button variant="ghost" size="sm" onClick={() => void onDisconnect()} disabled={loading}>
              Disconnect
            </Button>
          </div>

          <section className="rounded-xl border border-line bg-surface">
            <div className="border-b border-line px-5 py-4">
              <h2 className="text-sm font-medium text-ink-soft">Indexes</h2>
              <p className="mt-1 text-xs text-ink-muted">
                {indexes.length} visible (internal indexes hidden)
              </p>
            </div>
            <ul className="max-h-64 overflow-y-auto">
              {indexes.map((idx) => (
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
                    <span className="text-xs text-ink-muted">{idx.docs.toLocaleString()} events</span>
                  </button>
                </li>
              ))}
              {!loading && indexes.length === 0 && (
                <li className="px-5 py-8 text-center text-sm text-ink-muted">No indexes found.</li>
              )}
            </ul>
          </section>

          <section className="space-y-4 rounded-xl border border-line bg-surface p-5">
            <h2 className="text-sm font-medium text-ink-soft">Bind to project</h2>
            <label className="block space-y-1.5">
              <span className="text-xs text-ink-muted">Index</span>
              <input
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm text-ink"
                value={selectedIndex}
                onChange={(e) => setSelectedIndex(e.target.value)}
                placeholder="main"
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
              <span className="text-xs text-ink-muted">Sourcetype (optional)</span>
              <input
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
                value={sourcetype}
                onChange={(e) => setSourcetype(e.target.value)}
                placeholder="fastapi:app"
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
