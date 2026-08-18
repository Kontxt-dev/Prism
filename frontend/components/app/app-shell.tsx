"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ChevronLeft,
  ChevronRight,
  FolderGit2,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  Moon,
  Plug,
  Settings,
  Sun,
} from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { useTheme } from "@/components/providers/theme-provider";
import BoxLoader from "@/components/ui/box-loader";
import { LogoMark } from "@/components/ui/logo";
import { siteConfig } from "@/config/site";
import { cn } from "@/lib/utils";

const ease = [0.16, 1, 0.3, 1] as const;

const navSpring = { type: "spring" as const, stiffness: 420, damping: 32, mass: 0.7 };

const pageVariants = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0, transition: { duration: 0.32, ease } },
  exit: { opacity: 0, y: -6, transition: { duration: 0.18, ease } },
};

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
    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-elevated text-[11px] font-semibold tracking-wide text-ink ring-2 ring-line">
      {initials}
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
        "flex items-center gap-3 rounded-md px-3 py-2.5 text-ink-faint transition-all duration-micro ease-premium",
        "hover:bg-elevated hover:text-ink",
        collapsed && "justify-center px-2",
      )}
    >
      {isDark ? (
        <Sun className="h-4 w-4 shrink-0" strokeWidth={1.75} />
      ) : (
        <Moon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
      )}
      {!collapsed && (
        <span className="text-[13px] font-medium tracking-[-0.01em]">
          {isDark ? "Light mode" : "Dark mode"}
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
  icon: React.ElementType;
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
        "group relative flex items-center gap-3 rounded-md px-3 py-2 transition-[color,background-color] duration-micro ease-premium",
        collapsed && "justify-center px-2",
        active ? "nav-item-active-bar text-ink" : "text-ink-muted hover:bg-elevated/80 hover:text-ink",
      )}
    >
      {/* Sliding glass pill — shared layoutId for spring morph */}
      {active && (
        <motion.span
          layoutId="nav-active-pill"
          className="nav-pill absolute inset-0 -z-0"
          transition={navSpring}
        />
      )}

      <span
        className={cn(
          "relative z-[1] flex h-8 w-8 shrink-0 items-center justify-center rounded-md transition-all duration-micro",
          active
            ? "bg-brand/12 text-brand"
            : "text-ink-faint group-hover:bg-elevated group-hover:text-ink-muted",
        )}
      >
        <Icon className="h-[17px] w-[17px]" strokeWidth={active ? 2 : 1.75} />
      </span>

      {!collapsed && (
        <span
          className={cn(
            "relative z-[1] text-[13px] tracking-[-0.015em] transition-all",
            active ? "font-semibold text-ink" : "font-medium",
          )}
        >
          {label}
        </span>
      )}

      {active && !collapsed && (
        <motion.span
          layoutId="nav-active-dot"
          className="relative z-[1] ml-auto h-1.5 w-1.5 rounded-full bg-brand"
          transition={navSpring}
        />
      )}
    </Link>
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
    <div className="relative flex h-dvh overflow-hidden bg-canvas">
      <aside
        className={cn(
          "z-20 hidden h-full shrink-0 flex-col border-r border-line bg-surface md:flex",
          "transition-[width] duration-300 ease-premium",
          collapsed ? "w-[72px]" : "w-[240px]",
        )}
      >
          <div
            className={cn(
              "flex h-[64px] shrink-0 items-center px-3.5",
              collapsed ? "justify-center" : "justify-between",
            )}
          >
            <Link
              href="/app"
              className={cn("flex items-center gap-2.5 overflow-hidden", collapsed && "justify-center")}
              title={siteConfig.name}
            >
              <LogoMark size="sm" />
              {!collapsed && (
                <span className="font-display text-[15px] font-semibold tracking-[-0.04em] text-ink">
                  Kontxt<span className="text-brand">.dev</span>
                </span>
              )}
            </Link>

            {!collapsed && (
              <button
                type="button"
                onClick={() => setCollapsed(true)}
                className="rounded-xl p-1.5 text-ink-faint transition hover:bg-elevated hover:text-ink-muted"
                aria-label="Collapse sidebar"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
            )}
          </div>

          {collapsed && (
            <button
              type="button"
              onClick={() => setCollapsed(false)}
              className="mx-auto mb-2 shrink-0 rounded-xl p-1.5 text-ink-faint transition hover:bg-elevated hover:text-ink-muted"
              aria-label="Expand sidebar"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          )}

          <nav className={cn("flex-1 space-y-1 overflow-y-auto px-2.5 py-1", collapsed && "px-2")}>
            {navItems.map((item) => (
              <NavLink key={item.href} {...item} collapsed={collapsed} />
            ))}
          </nav>

          <div className="mt-auto shrink-0 space-y-1 border-t border-line/70 p-2.5">
            <ThemeToggle collapsed={collapsed} />

            {!collapsed && user && (
              <div className="mb-1 flex items-center gap-2.5 rounded-lg bg-elevated/50 px-2.5 py-2 ring-1 ring-line">
                <UserAvatar name={user.full_name} email={user.email} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] font-medium tracking-[-0.01em] text-ink">
                    {user.full_name ?? user.email}
                  </p>
                  {user.full_name && (
                    <p className="truncate text-[11px] text-ink-muted">{user.email}</p>
                  )}
                </div>
              </div>
            )}

            {collapsed && user && (
              <div className="flex justify-center py-1.5">
                <UserAvatar name={user.full_name} email={user.email} />
              </div>
            )}

            <button
              type="button"
              onClick={handleSignOut}
              title={collapsed ? "Sign out" : undefined}
              className={cn(
                "flex w-full items-center gap-3 rounded-md px-3 py-2.5 text-ink-faint",
                "transition-all duration-micro ease-premium hover:bg-red-500/10 hover:text-red-500",
                collapsed && "justify-center px-2",
              )}
            >
              <LogOut className="h-4 w-4 shrink-0" strokeWidth={1.75} />
              {!collapsed && (
                <span className="text-[13px] font-medium tracking-[-0.01em]">Sign out</span>
              )}
            </button>
          </div>
        </aside>

        <main className="flex min-h-0 min-w-0 flex-1 flex-col canvas-grid">
          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-line bg-surface/90 px-4 py-3 backdrop-blur-md md:hidden">
              <Link href="/app" className="flex items-center gap-2.5">
                <LogoMark size="sm" />
                <span className="font-display text-[14px] font-semibold tracking-[-0.04em] text-ink">
                  Kontxt<span className="text-brand">.dev</span>
                </span>
              </Link>
              <ThemeToggle collapsed />
            </div>

          <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden">
            <AnimatePresence mode="wait">
              <motion.div
                key={pathname}
                variants={pageVariants}
                initial="initial"
                animate="animate"
                exit="exit"
                className="min-h-full"
              >
                {children}
              </motion.div>
            </AnimatePresence>
          </div>
        </main>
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
    <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1
          className={cn(
            "font-display text-display-lg text-ink",
            eyebrow && "mt-2",
          )}
        >
          {title}
        </h1>
        {description && (
          <p className="mt-2 max-w-2xl text-[14.5px] leading-relaxed tracking-[-0.011em] text-ink-muted">
            {description}
          </p>
        )}
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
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
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-line-strong bg-elevated/40 px-6 py-16 text-center">
      {Icon && (
        <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-lg border border-line bg-surface">
          <Icon className="h-6 w-6 text-ink-faint" strokeWidth={1.75} />
        </div>
      )}
      <p className="font-display text-[15px] font-semibold tracking-[-0.02em] text-ink">{title}</p>
      {description && (
        <p className="mt-2 max-w-sm text-[13.5px] leading-relaxed text-ink-muted">{description}</p>
      )}
      {action && <div className="mt-6">{action}</div>}
    </div>
  );
}
