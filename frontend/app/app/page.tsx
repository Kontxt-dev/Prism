"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { ActiveWorkspaceCard } from "@/components/app/active-workspace-card";
import { useAsyncData } from "@/lib/hooks/use-async-data";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { getActiveWorkspace, listConnections } from "@/lib/api/connections";
import { listTasks } from "@/lib/api/tasks";

export default function DashboardPage() {
  const router = useRouter();
  const { data: connections, loading: connectionsLoading } = useAsyncData(() => listConnections());
  const { data: tasks, loading: tasksLoading } = useAsyncData(() => listTasks(5));
  const { data: workspace, loading: workspaceLoading, reload: reloadWorkspace } = useAsyncData(
    () => getActiveWorkspace(),
    { poll: 10000 }, // poll every 10s to reflect indexing progress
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
          <Button
            onClick={() => router.push("/app/tasks/new")}
            className="bg-white text-void hover:bg-white/90"
          >
            New task
          </Button>
        }
      />

      <div className="mt-10 grid gap-4 lg:grid-cols-3">
        {/* Active workspace — full width on small, 2/3 on large */}
        <div className="lg:col-span-2">
          <ActiveWorkspaceCard
            workspace={workspace ?? null}
            loading={workspaceLoading}
            onSynced={reloadWorkspace}
          />
        </div>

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
