"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, FolderGit2, Plug, Settings, Zap } from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { Container } from "@/components/ui/container";
import { listAgentDevices, listProjects, type AgentDeviceDetail, type Project } from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

function StatCard({
  label,
  value,
  sublabel,
  accent = "default",
}: {
  label: string;
  value: string | number;
  sublabel?: string;
  accent?: "cyan" | "violet" | "emerald" | "default";
}) {
  return (
    <div
      className={cn(
        "card-elevated rounded-2xl p-5",
        accent === "cyan" && "border-cyan-400/15",
        accent === "violet" && "border-violet-400/15",
        accent === "emerald" && "border-emerald-400/15",
      )}
    >
      <p className="font-mono text-[9px] uppercase tracking-widest text-white/30">{label}</p>
      <p
        className={cn(
          "mt-2 font-display text-3xl font-bold tracking-tight",
          accent === "cyan" && "text-cyan-100",
          accent === "violet" && "text-violet-100",
          accent === "emerald" && "text-emerald-100",
          accent === "default" && "text-white",
        )}
      >
        {value}
      </p>
      {sublabel && <p className="mt-1 text-xs text-white/30">{sublabel}</p>}
    </div>
  );
}

function QuickLink({
  href,
  icon: Icon,
  label,
  description,
  accent,
}: {
  href: string;
  icon: React.ElementType;
  label: string;
  description: string;
  accent: "cyan" | "violet" | "amber";
}) {
  const accentMap = {
    cyan: "border-cyan-400/15 hover:border-cyan-400/25 hover:shadow-[0_0_30px_rgba(34,211,238,0.06)]",
    violet: "border-violet-400/15 hover:border-violet-400/25 hover:shadow-[0_0_30px_rgba(167,139,250,0.06)]",
    amber: "border-amber-400/15 hover:border-amber-400/25 hover:shadow-[0_0_30px_rgba(251,191,36,0.06)]",
  };
  const iconMap = {
    cyan: "border-cyan-400/20 bg-cyan-400/10 text-cyan-300",
    violet: "border-violet-400/20 bg-violet-400/10 text-violet-300",
    amber: "border-amber-400/20 bg-amber-400/10 text-amber-300",
  };

  return (
    <Link
      href={href}
      className={cn(
        "group flex items-center gap-4 rounded-2xl border p-5 transition-all duration-200",
        "bg-white/[0.02] hover:bg-white/[0.04]",
        accentMap[accent],
      )}
    >
      <div className={cn("flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border", iconMap[accent])}>
        <Icon className="h-5 w-5" />
      </div>
      <div className="min-w-0 flex-1">
        <p className="font-display text-[15px] font-semibold text-white">{label}</p>
        <p className="mt-0.5 text-xs text-white/40">{description}</p>
      </div>
      <ArrowRight className="h-4 w-4 shrink-0 text-white/20 transition-transform group-hover:translate-x-0.5 group-hover:text-white/40" />
    </Link>
  );
}

export default function DashboardPage() {
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const [projects, setProjects] = useState<Project[]>([]);
  const [devices, setDevices] = useState<AgentDeviceDetail[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!accessToken) return;
    try {
      const [p, d] = await Promise.all([listProjects(accessToken), listAgentDevices(accessToken)]);
      setProjects(p);
      setDevices(d);
    } catch {
      /* silent */
    } finally {
      setLoading(false);
    }
  }, [accessToken]);

  useEffect(() => {
    void load();
  }, [load]);

  const firstName = user?.full_name?.split(" ")[0] ?? null;
  const onlineDevices = devices.filter((d) => d.is_online).length;
  const fullyIndexed = projects.filter((p) => p.index_status === "ready_semantic").length;
  const totalFiles = projects.reduce((s, p) => s + p.file_count, 0);
  const totalSymbols = projects.reduce((s, p) => s + p.symbol_count, 0);

  return (
    <Container className="py-10 sm:py-12">
      {/* Welcome */}
      <div className="mb-10">
        <p className="font-mono text-[10px] uppercase tracking-widest text-white/30">Dashboard</p>
        <h1 className="mt-2 font-display text-3xl font-bold tracking-tight sm:text-4xl">
          {firstName ? (
            <>
              Welcome back,{" "}
              <span className="text-gradient-cyan">{firstName}</span>
            </>
          ) : (
            <span className="text-gradient-cyan">Welcome</span>
          )}
        </h1>
        <p className="mt-2.5 text-sm text-white/40">
          {user?.email}
          {user?.company ? ` · ${user.company}` : ""}
        </p>
      </div>

      {/* Stats */}
      {loading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="skeleton h-24 rounded-2xl" />
          ))}
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard
            label="Computers"
            value={devices.length}
            sublabel={onlineDevices > 0 ? `${onlineDevices} online` : "none online"}
            accent="cyan"
          />
          <StatCard
            label="Repositories"
            value={projects.length}
            sublabel={fullyIndexed > 0 ? `${fullyIndexed} fully indexed` : undefined}
            accent="violet"
          />
          <StatCard
            label="Files indexed"
            value={totalFiles.toLocaleString()}
            accent="default"
          />
          <StatCard
            label="Symbols"
            value={totalSymbols.toLocaleString()}
            accent="emerald"
          />
        </div>
      )}

      {/* Quick links */}
      <div className="mt-10">
        <h2 className="mb-4 font-display text-lg font-semibold text-white">Quick access</h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <QuickLink
            href="/app/projects"
            icon={FolderGit2}
            label="Projects"
            description="Pair your computer and index repositories"
            accent="cyan"
          />
          <QuickLink
            href="/app/connections"
            icon={Plug}
            label="Connections"
            description="Connect GitHub for remote indexing"
            accent="violet"
          />
          <QuickLink
            href="/app/settings"
            icon={Settings}
            label="Settings"
            description="Manage your account and agent downloads"
            accent="amber"
          />
        </div>
      </div>

      {/* Getting started */}
      {!loading && projects.length === 0 && (
        <div className="mt-10 rounded-2xl border border-prism-cyan/15 bg-gradient-to-br from-cyan-400/[0.06] to-transparent p-6 sm:p-8">
          <div className="flex items-start gap-4">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-prism-cyan/20 bg-prism-cyan/10">
              <Zap className="h-5 w-5 text-prism-cyan" />
            </div>
            <div>
              <h3 className="font-display text-[17px] font-semibold text-white">
                Get started with Code Intelligence
              </h3>
              <p className="mt-1.5 text-sm leading-relaxed text-white/50">
                Install Prism Agent on your computer, connect it with a pairing code, then index a
                repository. You'll get graph insights, semantic search, and more.
              </p>
              <Link
                href="/app/projects"
                className="mt-4 inline-flex items-center gap-2 rounded-xl border border-cyan-400/30 bg-cyan-400/10 px-4 py-2 text-sm font-medium text-cyan-200 transition hover:bg-cyan-400/20"
              >
                Start indexing
                <ArrowRight className="h-4 w-4" />
              </Link>
            </div>
          </div>
        </div>
      )}

      {/* Indexed projects summary */}
      {!loading && projects.length > 0 && (
        <div className="mt-10">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="font-display text-lg font-semibold text-white">Recent projects</h2>
            <Link
              href="/app/projects"
              className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-white/30 hover:text-white/60 transition-colors"
            >
              View all
              <ArrowRight className="h-3 w-3" />
            </Link>
          </div>
          <div className="space-y-2.5">
            {projects.slice(0, 4).map((project) => (
              <Link
                key={project.id}
                href="/app/projects"
                className="group flex items-center justify-between gap-4 rounded-xl border border-white/[0.07] bg-white/[0.02] px-4 py-3 transition-all hover:border-white/[0.12] hover:bg-white/[0.04]"
              >
                <div className="flex items-center gap-3">
                  <FolderGit2 className="h-4 w-4 shrink-0 text-white/30 group-hover:text-cyan-300 transition-colors" />
                  <div>
                    <p className="font-medium text-sm text-white/80 group-hover:text-white transition-colors">
                      {project.name}
                    </p>
                    <p className="font-mono text-[10px] text-white/30">
                      {project.file_count.toLocaleString()} files · {project.symbol_count.toLocaleString()} symbols
                    </p>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {project.index_status === "ready_semantic" ? (
                    <span className="badge-emerald">Indexed</span>
                  ) : project.index_status.startsWith("indexing") ? (
                    <span className="badge-amber">Indexing</span>
                  ) : (
                    <span className="badge-muted">{project.index_status}</span>
                  )}
                </div>
              </Link>
            ))}
          </div>
        </div>
      )}
    </Container>
  );
}
