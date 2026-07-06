"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  FolderOpen,
  LayoutDashboard,
  ListTodo,
  Plug,
  Settings,
} from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { LogoMark } from "@/components/ui/logo";
import { cn } from "@/lib/utils";

const navItems = [
  { href: "/app", label: "Dashboard", icon: LayoutDashboard, exact: true },
  { href: "/app/connections", label: "Connections", icon: Plug },
  { href: "/app/projects", label: "Projects", icon: FolderOpen },
  { href: "/app/tasks/new", label: "Tasks", icon: ListTodo },
  { href: "/app/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { user, logout } = useAuth();
  const [collapsed, setCollapsed] = useState(false);

  const handleSignOut = () => {
    void logout().finally(() => router.push("/"));
  };

  return (
    <div className="min-h-screen bg-void">
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_80%_40%_at_50%_-10%,rgba(34,211,238,0.06),transparent_50%)]" />

      <div className="relative flex min-h-screen">
        <aside
          className={cn(
            "sticky top-0 hidden h-screen shrink-0 flex-col border-r border-white/[0.06] bg-void/80 backdrop-blur-xl transition-all duration-200 md:flex",
            collapsed ? "w-[72px]" : "w-60",
          )}
        >
          <div className="flex h-16 items-center justify-between border-b border-white/[0.06] px-4">
            <Link href="/app" className="flex items-center gap-3 overflow-hidden">
              <LogoMark size="sm" />
              {!collapsed && <span className="font-display text-base font-bold">Prism</span>}
            </Link>
            <button
              type="button"
              onClick={() => setCollapsed((v) => !v)}
              className="rounded-lg p-1.5 text-white/35 transition hover:bg-white/[0.06] hover:text-white/70"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            >
              {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
            </button>
          </div>

          <nav className="flex-1 space-y-1 p-3">
            {navItems.map((item) => {
              const active = item.exact
                ? pathname === item.href
                : pathname.startsWith(item.href);
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  title={collapsed ? item.label : undefined}
                  className={cn(
                    "flex items-center gap-3 rounded-xl px-3 py-2.5 font-mono text-[11px] uppercase tracking-wider transition-colors",
                    active
                      ? "bg-white/[0.08] text-white"
                      : "text-white/40 hover:bg-white/[0.04] hover:text-white/70",
                  )}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span>{item.label}</span>}
                </Link>
              );
            })}
          </nav>

          <div className="border-t border-white/[0.06] p-3">
            {!collapsed && (
              <p className="mb-3 truncate px-3 font-mono text-[10px] text-white/35">
                {user?.full_name ?? user?.email}
              </p>
            )}
            <Button
              onClick={handleSignOut}
              className={cn(
                "glass w-full text-xs text-white/70 hover:text-white",
                collapsed ? "px-0" : "",
              )}
            >
              {collapsed ? "Out" : "Sign out"}
            </Button>
          </div>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-14 items-center justify-between border-b border-white/[0.06] px-4 md:hidden">
            <Link href="/app" className="flex items-center gap-2">
              <LogoMark size="sm" />
              <span className="font-display text-sm font-bold">Prism</span>
            </Link>
            <Button onClick={handleSignOut} className="glass h-8 px-3 text-xs text-white/70">
              Sign out
            </Button>
          </header>

          <main className="relative flex-1 pb-20 md:pb-0">{children}</main>

          <nav className="fixed inset-x-0 bottom-0 z-40 border-t border-white/[0.06] bg-void/95 backdrop-blur-xl md:hidden">
            <div className="flex items-center justify-around px-1 py-2">
              {navItems.map((item) => {
                const active = item.exact
                  ? pathname === item.href
                  : pathname.startsWith(item.href);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={cn(
                      "flex flex-1 flex-col items-center gap-1 rounded-lg py-2 font-mono text-[9px] uppercase tracking-wider transition-colors",
                      active ? "text-prism-cyan" : "text-white/35",
                    )}
                  >
                    <Icon className="h-4 w-4" />
                    {item.label}
                  </Link>
                );
              })}
            </div>
          </nav>
        </div>
      </div>
    </div>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  action,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
      <div className="max-w-2xl">
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1 className="heading-display mt-3 text-3xl sm:text-4xl">{title}</h1>
        {description && <p className="body-lg mt-4">{description}</p>}
      </div>
      {action}
    </div>
  );
}

export function LoadingState({ message = "Loading…" }: { message?: string }) {
  return (
    <div className="flex min-h-[40vh] items-center justify-center">
      <p className="font-mono text-sm text-white/40">{message}</p>
    </div>
  );
}
