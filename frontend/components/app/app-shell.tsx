"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useAuth } from "@/components/providers/auth-provider";
import { useTheme } from "@/components/providers/theme-provider";
import {
  IconChat,
  IconConnections,
  IconDashboard,
  IconEval,
  IconMoon,
  IconPanelCollapse,
  IconPanelExpand,
  IconProjects,
  IconSessions,
  IconSettings,
  IconUsage,
  IconSignOut,
  IconSun,
} from "@/components/app/sidebar-icons";
import BoxLoader from "@/components/ui/box-loader";
import { LogoMark } from "@/components/ui/logo";
import { siteConfig } from "@/config/site";
import { cn } from "@/lib/utils";

const SIDEBAR_COLLAPSE_KEY = "kontxt_sidebar_collapsed";

const primaryNav = [
  { href: "/app", label: "Dashboard", icon: IconDashboard, exact: true },
  { href: "/app/chat", label: "Chat", icon: IconChat },
  { href: "/app/projects", label: "Projects", icon: IconProjects },
  { href: "/app/evaluation", label: "Eval", icon: IconEval },
] as const;

const secondaryNav = [
  { href: "/app/connections", label: "Connections", icon: IconConnections },
  { href: "/app/sessions", label: "Sessions", icon: IconSessions },
  { href: "/app/usage", label: "Gemini usage", icon: IconUsage },
  { href: "/app/settings", label: "Settings", icon: IconSettings },
] as const;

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
    <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-brand text-[11px] font-semibold text-white shadow-btn ring-2 ring-[rgb(var(--sidebar-bg))]">
      {initials}
      <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-[rgb(var(--sidebar-bg))] bg-emerald-400" />
    </div>
  );
}

function ThemeToggle({ collapsed }: { collapsed?: boolean }) {
  const { theme, toggleTheme } = useTheme();
  const isDark = theme === "dark";

  return (
    <button
      type="button"
      onClick={toggleTheme}
      title={isDark ? "Switch to light mode" : "Switch to dark mode"}
      aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
      className={cn(
        "ix-press group flex w-full items-center gap-2.5 rounded-[10px] px-2 py-1.5 text-ink-faint transition-colors hover:bg-elevated/80 hover:text-ink",
        collapsed && "justify-center px-1.5",
      )}
    >
      <span className="nav-item-icon text-ink-muted group-hover:text-ink">
        {isDark ? <IconSun strokeWidth={1.5} /> : <IconMoon strokeWidth={1.5} />}
      </span>
      {!collapsed && (
        <span className="flex-1 text-left text-[12.5px] font-medium tracking-[-0.01em]">
          {isDark ? "Light mode" : "Dark mode"}
        </span>
      )}
      {!collapsed && (
        <span
          className={cn(
            "flex h-5 w-9 shrink-0 items-center rounded-full border border-line p-0.5 transition-colors",
            isDark ? "justify-end bg-brand/25" : "justify-start bg-elevated",
          )}
          aria-hidden
        >
          <span
            className={cn(
              "h-3.5 w-3.5 rounded-full shadow-card transition-colors duration-150",
              isDark ? "bg-brand" : "bg-ink-muted",
            )}
          />
        </span>
      )}
    </button>
  );
}

function NavLink({
  href,
  label,
  icon: Icon,
  exact,
  collapsed,
}: {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  exact?: boolean;
  collapsed: boolean;
}) {
  const pathname = usePathname();
  const active = exact ? pathname === href : pathname.startsWith(href);

  return (
    <Link
      href={href}
      title={collapsed ? label : undefined}
      className={cn(
        "nav-item group",
        collapsed && "justify-center px-1.5",
        active && "nav-item-active",
      )}
    >
      {active && !collapsed && <span className="nav-item-rail" aria-hidden />}
      <span
        className={cn(
          "nav-item-icon",
          !active && "text-ink-faint group-hover:text-ink-muted",
          active && "text-brand",
        )}
      >
        <Icon strokeWidth={active ? 1.75 : 1.5} />
      </span>
      {!collapsed && (
        <span
          className={cn(
            "text-[13px] tracking-[-0.015em]",
            active ? "font-semibold text-ink" : "font-medium",
          )}
        >
          {label}
        </span>
      )}
    </Link>
  );
}

function NavGroup({
  label,
  items,
  collapsed,
}: {
  label: string;
  items: readonly {
    href: string;
    label: string;
    icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
    exact?: boolean;
  }[];
  collapsed: boolean;
}) {
  return (
    <div className="space-y-0.5">
      {!collapsed && (
        <p className="mb-1.5 px-2.5 text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
          {label}
        </p>
      )}
      {items.map((item) => (
        <NavLink key={item.href} {...item} collapsed={collapsed} />
      ))}
    </div>
  );
}

/** Soft enter on section change — no remount (key) so pages stay intact */
function ShellRouteFrame({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const frameRef = useRef<HTMLDivElement>(null);
  const skipFirst = useRef(true);
  // Full-bleed pages need a locked viewport height; others scroll naturally
  const fillHeight =
    pathname.startsWith("/app/chat") || pathname.startsWith("/app/sessions");

  useLayoutEffect(() => {
    if (skipFirst.current) {
      skipFirst.current = false;
      return;
    }
    const el = frameRef.current;
    if (!el) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    el.classList.remove("route-enter");
    void el.offsetWidth;
    el.classList.add("route-enter");
  }, [pathname]);

  return (
    <div className="relative min-h-0 flex-1 overflow-hidden">
      <div
        className={cn(
          "absolute inset-0 overflow-x-hidden",
          fillHeight ? "overflow-hidden" : "overflow-y-auto",
        )}
      >
        <div
          ref={frameRef}
          className={cn(fillHeight ? "flex h-full min-h-0 flex-col overflow-hidden" : "min-h-full")}
        >
          {children}
        </div>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { user, logout } = useAuth();
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    try {
      const stored = localStorage.getItem(SIDEBAR_COLLAPSE_KEY);
      if (stored === "1") setCollapsed(true);
    } catch {
      /* ignore */
    }
  }, []);

  const setCollapsedPersist = (next: boolean) => {
    setCollapsed(next);
    try {
      localStorage.setItem(SIDEBAR_COLLAPSE_KEY, next ? "1" : "0");
    } catch {
      /* ignore */
    }
  };

  const handleSignOut = () => {
    void logout().finally(() => router.push("/"));
  };

  return (
    <div className="h-dvh overflow-hidden bg-canvas">
      <div className="flex h-full gap-0 p-0 md:gap-2 md:p-2">
        <aside
          className={cn(
            "shell-sidebar z-20 hidden h-full shrink-0 flex-col overflow-hidden md:flex",
            "rounded-xl transition-[width] duration-200 ease-out",
            collapsed ? "w-[72px]" : "w-[240px]",
          )}
        >
          <div
            className={cn(
              "shell-sidebar-brand flex shrink-0 items-center px-3",
              collapsed ? "h-[56px] justify-center" : "h-[60px] justify-between gap-2",
            )}
          >
            <Link
              href="/app"
              className={cn(
                "flex min-w-0 items-center gap-2.5 overflow-hidden rounded-lg outline-none focus-visible:shadow-focus",
                collapsed && "justify-center",
              )}
              title={siteConfig.name}
            >
              <LogoMark size="sm" className="shadow-btn" />
              {!collapsed && (
                <span className="min-w-0">
                  <span className="block truncate text-[14px] font-semibold leading-tight tracking-[-0.035em] text-ink">
                    Kontxt<span className="text-brand">.dev</span>
                  </span>
                  <span className="mt-0.5 block truncate text-[10.5px] font-medium tracking-[-0.01em] text-ink-faint">
                    Nothing starts from zero
                  </span>
                </span>
              )}
            </Link>
            {!collapsed && (
              <button
                type="button"
                onClick={() => setCollapsedPersist(true)}
                className="ix-press rounded-[9px] p-1.5 text-ink-faint transition-colors hover:bg-elevated hover:text-ink"
                aria-label="Collapse sidebar"
              >
                <IconPanelCollapse />
              </button>
            )}
          </div>

          {collapsed && (
            <button
              type="button"
              onClick={() => setCollapsedPersist(false)}
              className="ix-press mx-auto mb-1 rounded-[9px] p-1.5 text-ink-faint transition-colors hover:bg-elevated hover:text-ink"
              aria-label="Expand sidebar"
            >
              <IconPanelExpand />
            </button>
          )}

          <nav
            className={cn(
              "flex flex-1 flex-col gap-4 overflow-y-auto px-2.5 py-3",
              collapsed && "gap-3 px-2",
            )}
          >
            <NavGroup label="Workspace" items={primaryNav} collapsed={collapsed} />
            {!collapsed && <div className="mx-2 h-px bg-gradient-to-r from-transparent via-line to-transparent" />}
            {collapsed && <div className="mx-auto h-px w-6 bg-line" />}
            <NavGroup label="System" items={secondaryNav} collapsed={collapsed} />
          </nav>

          <div className="mt-auto shrink-0 p-2.5 pt-1">
            <div className="shell-footer-dock space-y-1 p-1.5">
              <ThemeToggle collapsed={collapsed} />

              {!collapsed && user && (
                <div className="shell-user-card">
                  <UserAvatar name={user.full_name} email={user.email} />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[12.5px] font-semibold tracking-[-0.02em] text-ink">
                      {user.full_name ?? user.email}
                    </p>
                    {user.full_name && (
                      <p className="truncate text-[11px] text-ink-muted">{user.email}</p>
                    )}
                    {user.team && (
                      <p className="truncate text-[11px] text-ink-muted">
                        {user.team.name} · {user.team.role.charAt(0).toUpperCase() + user.team.role.slice(1)}
                      </p>
                    )}
                  </div>
                </div>
              )}

              {collapsed && user && (
                <div className="flex justify-center py-1" title={user.full_name ?? user.email}>
                  <UserAvatar name={user.full_name} email={user.email} />
                </div>
              )}

              <button
                type="button"
                onClick={handleSignOut}
                title={collapsed ? "Sign out" : undefined}
                className={cn(
                  "ix-press flex w-full items-center gap-2.5 rounded-[10px] px-2 py-1.5 text-ink-faint transition-colors hover:bg-red-500/10 hover:text-red-500",
                  collapsed && "justify-center px-1.5",
                )}
              >
                <span className="nav-item-icon">
                  <IconSignOut />
                </span>
                {!collapsed && (
                  <span className="text-[12.5px] font-medium tracking-[-0.01em]">Sign out</span>
                )}
              </button>
            </div>
          </div>
        </aside>

        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="shell-main flex h-full min-h-0 flex-col overflow-hidden rounded-none md:rounded-xl">
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-line px-4 py-3 md:hidden">
              <Link href="/app" className="flex items-center gap-2.5">
                <LogoMark size="sm" />
                <span className="text-[14px] font-semibold tracking-[-0.03em] text-ink">
                  Kontxt<span className="text-brand">.dev</span>
                </span>
              </Link>
              <ThemeToggle collapsed />
            </div>

            <ShellRouteFrame>{children}</ShellRouteFrame>
          </div>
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
    <div className="rounded-xl border border-line bg-surface p-6 shadow-card light-edge sm:p-7">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-2xl">
          {eyebrow && <p className="eyebrow">{eyebrow}</p>}
          <h1 className="mt-1.5 text-[22px] font-semibold tracking-[-0.03em] text-ink sm:text-[26px]">
            {title}
          </h1>
          {description && (
            <p className="mt-2 text-[14px] leading-relaxed text-ink-muted">{description}</p>
          )}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    </div>
  );
}

export function LoadingState() {
  return (
    <div className="flex min-h-[50vh] items-center justify-center">
      <BoxLoader />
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
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-line bg-elevated/30 px-6 py-14 text-center shadow-card">
      {Icon && (
        <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-lg border border-line bg-surface shadow-card">
          <Icon className="h-5 w-5 text-ink-faint" strokeWidth={1.75} />
        </div>
      )}
      <p className="text-[14px] font-semibold tracking-[-0.02em] text-ink">{title}</p>
      {description && (
        <p className="mt-1.5 max-w-sm text-[13px] leading-relaxed text-ink-muted">{description}</p>
      )}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}
