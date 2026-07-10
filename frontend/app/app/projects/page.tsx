"use client";

import { useCallback, useEffect, useState } from "react";
import { Download, FolderGit2, Monitor, RefreshCw, Search, Sparkles } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { Input } from "@/components/ui/input";
import {
  connectProjectFromDevice,
  createPairingCode,
  deleteProject,
  formatApiError,
  getProjectInsights,
  getProjectStatus,
  listAgentDevices,
  listProjects,
  reindexProject,
  searchSymbols,
  type AgentDeviceDetail,
  type DiscoveredRepo,
  type Project,
  type SearchHit,
  type GraphInsights,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";

const STATUS_LABELS: Record<string, string> = {
  pending: "Pending",
  indexing_structural: "Indexing structure",
  ready_structural: "Structure ready",
  indexing_semantic: "Indexing semantics",
  ready_semantic: "Fully indexed",
  failed: "Failed",
};

function modeLabel(project: Project): string {
  if (project.index_mode === "hybrid") return "Hybrid";
  if (project.index_mode === "github_only" || project.source === "github") return "GitHub";
  if (project.index_mode === "agent_only" || project.source === "agent") return "Agent";
  return project.source;
}

function modeColor(mode: string): string {
  if (mode === "Hybrid") return "text-violet-300/90";
  if (mode === "GitHub") return "text-sky-300/90";
  return "text-amber-300/90";
}

function statusColor(status: string): string {
  if (status === "ready_semantic" || status === "ready_structural") return "text-emerald-300/90";
  if (status === "failed") return "text-red-300/90";
  if (status.startsWith("indexing")) return "text-cyan-300/90";
  return "text-white/50";
}

export default function ProjectsPage() {
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pairingCode, setPairingCode] = useState<string | null>(null);
  const [pairingExpires, setPairingExpires] = useState<string | null>(null);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<SearchHit[]>([]);
  const [insights, setInsights] = useState<GraphInsights | null>(null);
  const [busy, setBusy] = useState(false);

  const loadAll = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    setError(null);
    try {
      const [projectData, deviceData] = await Promise.all([
        listProjects(accessToken),
        listAgentDevices(accessToken),
      ]);
      setProjects(projectData);
      setDevices(deviceData);
      if (!selectedDeviceId && deviceData.length > 0) {
        setSelectedDeviceId(deviceData[0].id);
      }
      if (!selectedId && projectData.length > 0) {
        setSelectedId(projectData[0].id);
      }
    } catch (err) {
      setError(formatApiError(err, "Failed to load"));
    } finally {
      setLoading(false);
    }
  }, [accessToken, selectedDeviceId, selectedId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!accessToken || !selectedId) return;
    void getProjectInsights(accessToken, selectedId)
      .then(setInsights)
      .catch(() => setInsights(null));
  }, [accessToken, selectedId, projects]);

  useEffect(() => {
    if (!accessToken) return;
    const interval = setInterval(() => {
      void listAgentDevices(accessToken).then(setDevices).catch(() => undefined);
      if (selectedId) {
        void getProjectStatus(accessToken, selectedId)
          .then((status) => {
            setProjects((prev) =>
              prev.map((p) =>
                p.id === selectedId
                  ? {
                      ...p,
                      index_status: status.index_status,
                      file_count: status.file_count,
                      symbol_count: status.symbol_count,
                    }
                  : p,
              ),
            );
          })
          .catch(() => undefined);
      }
    }, 5000);
    return () => clearInterval(interval);
  }, [accessToken, selectedId]);

  const handleCreatePairingCode = async () => {
    if (!accessToken) return;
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

  const handleIndexRepo = async (repo: DiscoveredRepo) => {
    if (!accessToken || !selectedDeviceId) return;
    setBusy(true);
    setError(null);
    try {
      const project = await connectProjectFromDevice(accessToken, {
        device_id: selectedDeviceId,
        name: repo.name,
        host_root_path: repo.path,
      });
      setProjects((prev) => [project, ...prev]);
      setSelectedId(project.id);
    } catch (err) {
      setError(formatApiError(err, "Failed to start indexing"));
    } finally {
      setBusy(false);
    }
  };

  const handleReindex = async (projectId: string) => {
    if (!accessToken) return;
    setBusy(true);
    try {
      const updated = await reindexProject(accessToken, projectId);
      setProjects((prev) => prev.map((p) => (p.id === projectId ? updated : p)));
    } catch (err) {
      setError(formatApiError(err, "Failed to reindex"));
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (projectId: string) => {
    if (!accessToken) return;
    setBusy(true);
    try {
      await deleteProject(accessToken, projectId);
      setProjects((prev) => prev.filter((p) => p.id !== projectId));
      if (selectedId === projectId) setSelectedId(null);
    } catch (err) {
      setError(formatApiError(err, "Failed to remove project"));
    } finally {
      setBusy(false);
    }
  };

  const handleSearch = async () => {
    if (!accessToken || !selectedId || !searchQuery.trim()) return;
    setBusy(true);
    try {
      const result = await searchSymbols(accessToken, selectedId, searchQuery.trim(), "hybrid");
      setSearchHits(result.hits);
    } catch (err) {
      setError(formatApiError(err, "Search failed"));
    } finally {
      setBusy(false);
    }
  };

  const selectedDevice = devices.find((d) => d.id === selectedDeviceId) ?? null;
  const selected = projects.find((p) => p.id === selectedId) ?? null;
  const repos = (selectedDevice?.repos_json ?? []) as DiscoveredRepo[];

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Plane 2"
        title="Code Intelligence"
        description="Connect your computer with Prism Agent, then pick a repository to index — all clicks, no terminal."
        action={
          <Button onClick={() => void loadAll()} disabled={loading || busy}>
            <RefreshCw className="mr-2 h-4 w-4" />
            Refresh
          </Button>
        }
      />

      {error && (
        <p className="mt-6 rounded-xl border border-red-500/20 bg-red-500/10 px-4 py-3 text-sm text-red-200">
          {error}
        </p>
      )}

      <div className="mt-10 grid gap-6 lg:grid-cols-2">
        <section className="glass-strong rounded-2xl p-6">
          <div className="flex items-center gap-3">
            <Download className="h-5 w-5 text-cyan-300" />
            <h2 className="font-display text-lg font-semibold text-white">1. Install Prism Agent</h2>
          </div>
          <p className="mt-2 text-sm text-white/45">
            Download the desktop app for Windows, macOS, or Linux. Open it like any other app — no commands needed.
          </p>
          <p className="mt-3 font-mono text-[11px] text-white/35">
            Build: <code className="text-cyan-200/70">scripts/build-agent.ps1</code> → PrismAgent.exe
          </p>
        </section>

        <section className="glass-strong rounded-2xl p-6">
          <div className="flex items-center gap-3">
            <Monitor className="h-5 w-5 text-cyan-300" />
            <h2 className="font-display text-lg font-semibold text-white">2. Connect your computer</h2>
          </div>
          <p className="mt-2 text-sm text-white/45">
            Generate a code, enter it in Prism Agent, and your machine appears below.
          </p>
          <Button className="mt-4" onClick={() => void handleCreatePairingCode()} disabled={busy}>
            Generate pairing code
          </Button>
          {pairingCode && (
            <div className="mt-4 rounded-xl border border-cyan-400/25 bg-cyan-400/5 p-4 text-center">
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/40">Enter in Prism Agent</p>
              <p className="mt-2 font-display text-4xl font-bold tracking-[0.2em] text-cyan-100">{pairingCode}</p>
              {pairingExpires && (
                <p className="mt-2 font-mono text-[10px] text-white/35">Expires at {pairingExpires}</p>
              )}
            </div>
          )}
        </section>
      </div>

      <section className="mt-8 glass-strong rounded-2xl p-6">
        <h2 className="font-display text-lg font-semibold text-white">Your computers</h2>
        {loading ? (
          <p className="mt-4 font-mono text-xs text-white/35">Loading…</p>
        ) : devices.length === 0 ? (
          <p className="mt-4 text-sm text-white/45">
            No computers connected yet. Install Prism Agent and enter your pairing code.
          </p>
        ) : (
          <ul className="mt-4 space-y-3">
            {devices.map((device) => (
              <li
                key={device.id}
                className={`rounded-xl border px-4 py-3 ${
                  selectedDeviceId === device.id
                    ? "border-cyan-400/30 bg-cyan-400/5"
                    : "border-white/[0.06] bg-white/[0.02]"
                }`}
              >
                <button type="button" className="w-full text-left" onClick={() => setSelectedDeviceId(device.id)}>
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-medium text-white">{device.hostname || device.name}</p>
                    <span
                      className={`font-mono text-[10px] uppercase ${
                        device.is_online ? "text-emerald-300/90" : "text-white/35"
                      }`}
                    >
                      {device.is_online ? "Online" : "Offline"}
                    </span>
                  </div>
                  <p className="mt-1 font-mono text-[10px] text-white/35">
                    {device.system_json?.os as string}/{device.system_json?.arch as string} · Agent{" "}
                    {device.agent_version ?? "—"}
                  </p>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {selectedDevice && (
        <section className="mt-8 glass-strong rounded-2xl p-6">
          <h2 className="font-display text-lg font-semibold text-white">3. Pick a repository</h2>
          <p className="mt-1 text-sm text-white/45">
            Repositories discovered on {selectedDevice.hostname || selectedDevice.name}. Click to index.
          </p>
          {!selectedDevice.is_online ? (
            <p className="mt-4 text-sm text-amber-200/80">Open Prism Agent on that computer to go online.</p>
          ) : repos.length === 0 ? (
            <p className="mt-4 text-sm text-white/45">No git repositories found yet. Heartbeat will refresh the list.</p>
          ) : (
            <ul className="mt-4 space-y-2">
              {repos.map((repo) => (
                <li
                  key={repo.path}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.06] px-4 py-3"
                >
                  <div className="min-w-0">
                    <p className="font-medium text-white">{repo.name}</p>
                    <p className="truncate font-mono text-[11px] text-white/40">{repo.path}</p>
                  </div>
                  <Button onClick={() => void handleIndexRepo(repo)} disabled={busy}>
                    <FolderGit2 className="mr-2 h-4 w-4" />
                    Index
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <section className="mt-8 glass-strong rounded-2xl p-6">
        <h2 className="font-display text-lg font-semibold text-white">Indexed projects</h2>
        {projects.length === 0 ? (
          <p className="mt-4 text-sm text-white/45">Index a repository to see it here.</p>
        ) : (
          <ul className="mt-4 space-y-3">
            {projects.map((project) => (
              <li
                key={project.id}
                className={`rounded-xl border px-4 py-3 ${
                  selectedId === project.id ? "border-cyan-400/30 bg-cyan-400/5" : "border-white/[0.06]"
                }`}
              >
                <button type="button" className="w-full text-left" onClick={() => setSelectedId(project.id)}>
                  <div className="flex flex-wrap justify-between gap-2">
                    <p className="font-medium text-white">{project.name}</p>
                    <div className="flex items-center gap-2">
                      <span className={`font-mono text-[10px] uppercase ${modeColor(modeLabel(project))}`}>
                        {modeLabel(project)}
                      </span>
                      <span className={`font-mono text-[10px] uppercase ${statusColor(project.index_status)}`}>
                        {STATUS_LABELS[project.index_status] ?? project.index_status}
                      </span>
                    </div>
                  </div>
                  <p className="mt-1 font-mono text-[10px] text-white/35">
                    {project.file_count} files · {project.symbol_count} symbols
                    {project.github_repo_full_name ? ` · ${project.github_repo_full_name}` : ""}
                    {(project.local_ahead_count ?? 0) > 0
                      ? ` · ${project.local_ahead_count} local changes ahead`
                      : ""}
                  </p>
                </button>
                <Button className="mt-3" onClick={() => void handleReindex(project.id)} disabled={busy}>
                  Reindex
                </Button>
                <Button
                  className="mt-3 ml-2"
                  onClick={() => void handleDelete(project.id)}
                  disabled={busy}
                >
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {selected && selected.symbol_count > 0 && (
        <section className="mt-8 glass-strong rounded-2xl p-6">
          <h2 className="font-display text-lg font-semibold text-white">Search symbols</h2>
          <div className="mt-4 flex flex-wrap gap-3">
            <Input
              className="min-w-[240px] flex-1"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="e.g. UserService.login"
              onKeyDown={(e) => e.key === "Enter" && void handleSearch()}
            />
            <Button onClick={() => void handleSearch()} disabled={busy}>
              <Search className="mr-2 h-4 w-4" />
              Search
            </Button>
          </div>
          {searchHits.length > 0 && (
            <ul className="mt-5 space-y-2">
              {searchHits.map((hit) => (
                <li key={hit.symbol_id} className="rounded-lg border border-white/[0.06] px-3 py-2">
                  <p className="font-mono text-sm text-cyan-100/90">{hit.qualified_name}</p>
                  <p className="font-mono text-[11px] text-white/40">
                    {hit.file_path}:{hit.start_line}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {selected && insights && selected.index_status === "ready_semantic" && (
        <section className="mt-8 glass-strong rounded-2xl p-6">
          <div className="flex items-center gap-3">
            <Sparkles className="h-5 w-5 text-cyan-300" />
            <h2 className="font-display text-lg font-semibold text-white">Graph insights</h2>
          </div>
          {insights.graph_diff?.summary && insights.graph_diff.summary !== "no changes" && (
            <p className="mt-3 rounded-lg border border-cyan-400/20 bg-cyan-400/5 px-3 py-2 font-mono text-[11px] text-cyan-100/80">
              Last sync: {insights.graph_diff.summary}
            </p>
          )}
          {insights.god_nodes.length > 0 && (
            <div className="mt-5">
              <h3 className="text-sm font-medium text-white/70">Hub symbols</h3>
              <ul className="mt-2 space-y-1">
                {insights.god_nodes.slice(0, 5).map((node) => (
                  <li key={node.symbol_id} className="font-mono text-xs text-white/55">
                    {node.qualified_name}
                    <span className="ml-2 text-white/30">({node.edge_count} edges)</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {insights.communities.length > 0 && (
            <div className="mt-5">
              <h3 className="text-sm font-medium text-white/70">Communities</h3>
              <ul className="mt-2 space-y-2">
                {insights.communities.slice(0, 6).map((c) => (
                  <li key={c.community_id} className="rounded-lg border border-white/[0.06] px-3 py-2">
                    <p className="text-sm text-white">{c.label}</p>
                    <p className="font-mono text-[10px] text-white/35">
                      {c.symbol_count} symbols · {c.top_symbols.slice(0, 3).join(", ")}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {insights.surprising_connections.length > 0 && (
            <div className="mt-5">
              <h3 className="text-sm font-medium text-white/70">Surprising connections</h3>
              <ul className="mt-2 space-y-2">
                {insights.surprising_connections.slice(0, 4).map((conn, i) => (
                  <li key={i} className="rounded-lg border border-white/[0.06] px-3 py-2">
                    <p className="font-mono text-xs text-cyan-100/80">
                      {conn.from_name} → {conn.to_name}
                    </p>
                    <p className="mt-1 text-[11px] text-white/40">{conn.why}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
    </Container>
  );
}
