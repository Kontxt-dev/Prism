"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  FolderGit2,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  Plug,
  Settings,
} from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { LogoMark } from "@/components/ui/logo";
import { cn } from "@/lib/utils";

const navItems = [
  { href: "/app", label: "Dashboard", icon: LayoutDashboard, exact: true },
  { href: "/app/projects", label: "Projects", icon: FolderGit2 },
  { href: "/app/connections", label: "Connections", icon: Plug },
  { href: "/app/sessions", label: "Sessions", icon: MessageSquare },
  { href: "/app/settings", label: "Settings", icon: Settings },
];

function UserAvatar({ name, email }: { name?: string | null; email?: string }) {
  const initials = name
    ? name
        .split(" ")
        .map((n) => n[0])
        .slice(0, 2)
        .join("")
        .toUpperCase()
    : email?.[0]?.toUpperCase() ?? "?";

  return (
    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-prism-cyan/30 to-prism-violet/30 ring-1 ring-white/10">
      <span className="font-mono text-xs font-bold text-white/90">{initials}</span>
    </div>
  );
}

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
      {/* Ambient top glow */}
      <div className="pointer-events-none fixed inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-prism-cyan/20 to-transparent" />
      <div className="pointer-events-none fixed inset-0 bg-[radial-gradient(ellipse_80%_35%_at_50%_-8%,rgba(34,211,238,0.05),transparent_55%)]" />

      <div className="relative flex min-h-screen">
        {/* Sidebar */}
        <aside
          className={cn(
            "sticky top-0 hidden h-screen shrink-0 flex-col md:flex",
            "border-r border-white/[0.06] bg-void/90 backdrop-blur-2xl",
            "transition-all duration-300 ease-premium",
            collapsed ? "w-[68px]" : "w-[232px]",
          )}
        >
          {/* Top: Logo */}
          <div
            className={cn(
              "flex h-[60px] items-center border-b border-white/[0.06] px-4",
              collapsed ? "justify-center" : "justify-between",
            )}
          >
            <Link
              href="/app"
              className={cn("flex items-center gap-3 overflow-hidden", collapsed && "justify-center")}
              title="Prism"
            >
              <div className="shrink-0">
                <LogoMark size="sm" />
              </div>
              {!collapsed && (
                <span className="font-display text-[15px] font-bold tracking-tight text-white">
                  Prism
                </span>
              )}
            </Link>

            {!collapsed && (
              <button
                type="button"
                onClick={() => setCollapsed(true)}
                className="rounded-lg p-1.5 text-white/25 transition hover:bg-white/[0.06] hover:text-white/60"
                aria-label="Collapse sidebar"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Expand button when collapsed */}
          {collapsed && (
            <button
              type="button"
              onClick={() => setCollapsed(false)}
              className="mx-auto mt-1 rounded-lg p-1.5 text-white/25 transition hover:bg-white/[0.06] hover:text-white/60"
              aria-label="Expand sidebar"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          )}

          {/* Nav */}
          <nav className={cn("flex-1 p-2.5 space-y-0.5", collapsed && "pt-2")}>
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
                    "relative flex items-center gap-3 rounded-xl px-3 py-2.5 transition-all duration-200 ease-premium",
                    collapsed && "justify-center px-2",
                    active
                      ? "nav-item-active"
                      : "text-white/40 hover:bg-white/[0.05] hover:text-white/75",
                  )}
                >
                  <Icon
                    className={cn(
                      "h-[18px] w-[18px] shrink-0 transition-colors",
                      active ? "text-prism-cyan" : "text-current",
                    )}
                  />
                  {!collapsed && (
                    <span className="font-mono text-[11px] font-medium uppercase tracking-wider">
                      {item.label}
                    </span>
                  )}
                  {active && !collapsed && (
                    <span className="ml-auto h-1.5 w-1.5 rounded-full bg-prism-cyan opacity-60" />
                  )}
                </Link>
              );
            })}
          </nav>

          {/* Bottom: User */}
          <div className={cn("border-t border-white/[0.06] p-2.5 space-y-1")}>
            {/* User info */}
            {!collapsed && user && (
              <div className="flex items-center gap-2.5 rounded-xl px-3 py-2.5">
                <UserAvatar name={user.full_name} email={user.email} />
                <div className="min-w-0 flex-1">
                  <p className="truncate font-mono text-[10px] text-white/60">
                    {user.full_name ?? user.email}
                  </p>
                  {user.full_name && (
                    <p className="truncate font-mono text-[9px] text-white/30">{user.email}</p>
                  )}
                </div>
              </div>
            )}

            {collapsed && user && (
              <div className="flex justify-center py-1">
                <UserAvatar name={user.full_name} email={user.email} />
              </div>
            )}

            {/* Sign out */}
            <button
              type="button"
              onClick={handleSignOut}
              title={collapsed ? "Sign out" : undefined}
              className={cn(
                "flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-white/30",
                "transition-all duration-200 hover:bg-red-500/[0.08] hover:text-red-300/80",
                collapsed && "justify-center px-2",
              )}
            >
              <LogOut className="h-[15px] w-[15px] shrink-0" />
              {!collapsed && (
                <span className="font-mono text-[10px] uppercase tracking-wider">Sign out</span>
              )}
            </button>
          </div>
        </aside>

        {/* Main content */}
        <main className="min-w-0 flex-1">
          <div className="page-enter">{children}</div>
        </main>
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
    <div className="flex flex-wrap items-start justify-between gap-4">
      <div>
        {eyebrow && (
          <p className="font-mono text-[10px] uppercase tracking-widest text-prism-cyan/60">
            {eyebrow}
          </p>
        )}
        <h1 className="mt-1.5 font-display text-2xl font-bold tracking-tight text-white sm:text-3xl">
          {title}
        </h1>
        {description && (
          <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-white/45">{description}</p>
        )}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function LoadingState() {
  return (
    <div className="flex min-h-[50vh] items-center justify-center">
      <div className="flex items-center gap-3 text-white/30">
        <div className="dot-indexing" />
        <span className="font-mono text-xs">Loading…</span>
      </div>
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
}: {
  icon?: React.ElementType;
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      {Icon && (
        <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl border border-white/[0.08] bg-white/[0.03]">
          <Icon className="h-6 w-6 text-white/25" />
        </div>
      )}
      <p className="font-display text-sm font-medium text-white/50">{title}</p>
      {description && (
        <p className="mt-1.5 max-w-xs text-xs leading-relaxed text-white/30">{description}</p>
      )}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}
