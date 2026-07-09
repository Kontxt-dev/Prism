"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo } from "react";
import { Loader2 } from "lucide-react";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { ActiveWorkspaceCard } from "@/components/app/active-workspace-card";
import { CursorDiagnosticsPanel } from "@/components/app/cursor-diagnostics-panel";
import { isIndexingStatus, LiveIndicator } from "@/components/app/index-status-ui";
import { useAsyncData } from "@/lib/hooks/use-async-data";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { getActiveWorkspace, listConnections } from "@/lib/api/connections";
import { listProjects } from "@/lib/api/registry";
import { listTasks } from "@/lib/api/tasks";

function IndexActivityFeed({
  workspace,
  projectCount,
}: {
  workspace: {
    project_name: string | null;
    index_status: string | null;
    file_count: number;
    last_synced_at: string | null;
  } | null;
  projectCount: number;
}) {
  const indexing = isIndexingStatus(workspace?.index_status);

  if (!workspace?.project_name && projectCount === 0) {
    return (
      <div className="glass-strong rounded-2xl p-5">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Index activity
        </p>
        <p className="mt-2 text-sm text-white/40">Connect a project to see indexing updates here.</p>
        <Link href="/app/projects" className="mt-3 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan">
          Go to projects →
        </Link>
      </div>
    );
  }

  return (
    <div className="glass-strong rounded-2xl p-5">
      <div className="flex items-center justify-between gap-2">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Index activity
        </p>
        {indexing && <LiveIndicator active />}
      </div>

      {workspace?.project_name ? (
        <ul className="mt-3 space-y-2 text-sm">
          <li className="flex items-start gap-2 text-white/60">
            {indexing ? (
              <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-yellow-300/80" />
            ) : (
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400/80" />
            )}
            <span>
              <strong className="font-medium text-white/80">{workspace.project_name}</strong>
              {indexing
                ? " — scanning and building dependency graph"
                : ` — ${workspace.file_count.toLocaleString()} files indexed`}
            </span>
          </li>
          {workspace.last_synced_at && (
            <li className="pl-5 font-mono text-[10px] text-white/30">
              Last sync {new Date(workspace.last_synced_at).toLocaleString()}
            </li>
          )}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-white/40">
          {projectCount} project{projectCount !== 1 ? "s" : ""} connected — open one in Cursor to
          set the active workspace.
        </p>
      )}

      <Link
        href="/app/projects"
        className="mt-4 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan"
      >
        Manage projects →
      </Link>
    </div>
  );
}

export default function DashboardPage() {
  const router = useRouter();
  const { data: connections, loading: connectionsLoading } = useAsyncData(() => listConnections());
  const { data: tasks, loading: tasksLoading } = useAsyncData(() => listTasks(5));
  const { data: projects } = useAsyncData(() => listProjects(), { poll: 8000 });
  const {
    data: workspace,
    loading: workspaceLoading,
    reload: reloadWorkspace,
    reloading,
  } = useAsyncData(() => getActiveWorkspace(), { poll: 5000 });

  const liveActive = useMemo(
    () => isIndexingStatus(workspace?.index_status) || reloading,
    [workspace?.index_status, reloading],
  );

  if (connectionsLoading) return <LoadingState />;

  const connectedCount = connections?.connected_count ?? 0;
  const cursor = connections?.connectors.find((c) => c.connector.slug === "cursor");
  const cursorConnected = cursor?.connection?.status === "connected";

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Workspace"
        title="Welcome back"
        description="Connect your tools, describe a task, and copy a scoped prompt into Cursor or any AI assistant."
        action={
          <div className="flex items-center gap-2">
            <LiveIndicator active={liveActive} />
            <Button
              onClick={() => router.push("/app/tasks/new")}
              className="bg-white text-void hover:bg-white/90"
            >
              New task
            </Button>
          </div>
        }
      />

      <div className="mt-10 grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <ActiveWorkspaceCard
            workspace={workspace ?? null}
            loading={workspaceLoading}
            onSynced={reloadWorkspace}
          />
        </div>

        <div className="space-y-4">
          <CursorDiagnosticsPanel />
          <div className="glass-strong rounded-2xl p-6">
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Connections</p>
            <p className="mt-3 font-display text-2xl font-semibold text-white">
              {connectedCount > 0 ? `${connectedCount} connected` : "Nothing yet"}
            </p>
            <p className="mt-2 text-sm text-white/50">
              {cursorConnected
                ? `Cursor linked${cursor?.connection?.device_name ? ` on ${cursor.connection.device_name}` : ""}.`
                : "Start with Cursor to enable workspace sync."}
            </p>
            <Link
              href="/app/connections"
              className="mt-5 inline-block text-sm text-prism-cyan/80 hover:text-prism-cyan"
            >
              {cursorConnected ? "Manage connections →" : "Connect Cursor →"}
            </Link>
          </div>

          <IndexActivityFeed
            workspace={workspace ?? null}
            projectCount={projects?.count ?? 0}
          />
        </div>
      </div>

      <div className="mt-12">
        <div className="flex items-end justify-between gap-4">
          <div>
            <p className="eyebrow">Recent tasks</p>
            <h2 className="heading-display mt-2 text-xl">Your latest work</h2>
          </div>
          <Link href="/app/tasks/new" className="text-sm text-prism-cyan/80 hover:text-prism-cyan">
            New task →
          </Link>
        </div>

        {tasksLoading ? (
          <p className="mt-6 font-mono text-sm text-white/35">Loading tasks…</p>
        ) : tasks && tasks.length > 0 ? (
          <ul className="mt-6 space-y-3">
            {tasks.map((task) => (
              <li key={task.id}>
                <Link
                  href={`/app/tasks/${task.id}`}
                  className="block rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-4 transition hover:border-white/[0.12] hover:bg-white/[0.04]"
                >
                  <p className="truncate text-sm text-white/80">{task.raw_input}</p>
                  <p className="mt-1 font-mono text-[10px] uppercase tracking-wider text-white/35">
                    {task.status} · {new Date(task.created_at).toLocaleDateString()}
                  </p>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <div className="mt-6 rounded-2xl border border-dashed border-white/[0.08] p-8 text-center">
            <p className="text-sm text-white/45">No tasks yet.</p>
            <Button
              onClick={() => router.push("/app/tasks/new")}
              className="mt-4 bg-white text-void hover:bg-white/90"
            >
              Create your first task
            </Button>
          </div>
        )}
      </div>
    </Container>
  );
}
