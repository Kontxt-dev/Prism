"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  FolderGit2,
  LayoutDashboard,
  LogOut,
  MessageCircle,
  MessageCirclePlus,
  MessageSquare,
  Moon,
  Plug,
  Search,
  Settings,
  Sun,
} from "lucide-react";
import { useTheme } from "@/components/providers/theme-provider";
import { Keycap } from "@/components/ui/keycap";
import { modalOverlay, modalPanel } from "@/lib/motion";
import { cn } from "@/lib/utils";

type Command = {
  id: string;
  label: string;
  hint?: string;
  icon: React.ElementType;
  shortcut?: string;
  run: () => void;
};

export function CommandPalette({
  open,
  onOpenChange,
  onSignOut,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSignOut: () => void;
}) {
  const router = useRouter();
  const { theme, toggleTheme } = useTheme();
  const reduce = useReducedMotion();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const go = useCallback(
    (href: string) => {
      onOpenChange(false);
      router.push(href);
    },
    [onOpenChange, router],
  );

  const commands: Command[] = useMemo(
    () => [
      {
        id: "dash",
        label: "Go to Dashboard",
        icon: LayoutDashboard,
        shortcut: "G D",
        run: () => go("/app"),
      },
      {
        id: "chat",
        label: "Go to Chat",
        icon: MessageCircle,
        shortcut: "G C",
        run: () => go("/app/chat"),
      },
      {
        id: "new-chat",
        label: "New chat",
        hint: "Open chat composer",
        icon: MessageCirclePlus,
        run: () => go("/app/chat"),
      },
      {
        id: "projects",
        label: "Go to Projects",
        icon: FolderGit2,
        run: () => go("/app/projects"),
      },
      {
        id: "connections",
        label: "Go to Connections",
        icon: Plug,
        run: () => go("/app/connections"),
      },
      {
        id: "sessions",
        label: "Go to Sessions",
        icon: MessageSquare,
        run: () => go("/app/sessions"),
      },
      {
        id: "settings",
        label: "Go to Settings",
        icon: Settings,
        run: () => go("/app/settings"),
      },
      {
        id: "theme",
        label: theme === "dark" ? "Switch to light mode" : "Switch to dark mode",
        icon: theme === "dark" ? Sun : Moon,
        run: () => {
          toggleTheme();
          onOpenChange(false);
        },
      },
      {
        id: "signout",
        label: "Sign out",
        icon: LogOut,
        run: () => {
          onOpenChange(false);
          onSignOut();
        },
      },
    ],
    [go, onOpenChange, onSignOut, theme, toggleTheme],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (c) => c.label.toLowerCase().includes(q) || c.hint?.toLowerCase().includes(q),
    );
  }, [commands, query]);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActive(0);
    const t = window.setTimeout(() => inputRef.current?.focus(), 30);
    return () => window.clearTimeout(t);
  }, [open]);

  useEffect(() => {
    setActive(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onOpenChange(false);
        return;
      }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setActive((i) => Math.min(i + 1, Math.max(filtered.length - 1, 0)));
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setActive((i) => Math.max(i - 1, 0));
      }
      if (e.key === "Enter") {
        e.preventDefault();
        filtered[active]?.run();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, filtered, active, onOpenChange]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-[100] flex items-start justify-center bg-black/45 px-4 pt-[12vh] backdrop-blur-md"
          variants={reduce ? undefined : modalOverlay}
          initial={reduce ? false : "hidden"}
          animate="visible"
          exit="exit"
          onClick={() => onOpenChange(false)}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Command palette"
            variants={reduce ? undefined : modalPanel}
            initial={reduce ? false : "hidden"}
            animate="visible"
            exit="exit"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg overflow-hidden rounded-[12px] border border-line bg-surface shadow-float light-edge"
          >
            <div className="flex items-center gap-3 border-b border-line px-3.5 py-3">
              <Search className="h-4 w-4 shrink-0 text-ink-faint" strokeWidth={1.75} />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search commands…"
                className="h-8 w-full bg-transparent text-[14px] text-ink placeholder:text-ink-faint focus:outline-none"
              />
              <Keycap>Esc</Keycap>
            </div>

            <div className="max-h-[min(52vh,360px)] overflow-y-auto p-2">
              {filtered.length === 0 ? (
                <p className="px-3 py-8 text-center text-[13px] text-ink-muted">No matching commands</p>
              ) : (
                filtered.map((cmd, i) => {
                  const Icon = cmd.icon;
                  const isActive = i === active;
                  return (
                    <button
                      key={cmd.id}
                      type="button"
                      onMouseEnter={() => setActive(i)}
                      onClick={() => cmd.run()}
                      className={cn(
                        "relative flex w-full items-center gap-3 rounded-lg px-2.5 py-2.5 text-left transition-colors",
                        isActive ? "bg-surface-card text-ink" : "text-ink-soft hover:bg-elevated",
                      )}
                    >
                      {isActive && (
                        <span className="absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-full bg-brand" />
                      )}
                      <span
                        className={cn(
                          "flex h-8 w-8 items-center justify-center rounded-lg",
                          isActive ? "bg-brand/15 text-brand" : "bg-elevated text-ink-faint",
                        )}
                      >
                        <Icon className="h-4 w-4" strokeWidth={1.75} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-[13.5px] font-medium tracking-[-0.01em]">{cmd.label}</span>
                        {cmd.hint && (
                          <span className="block text-[11px] text-ink-faint">{cmd.hint}</span>
                        )}
                      </span>
                      {cmd.shortcut && <Keycap>{cmd.shortcut}</Keycap>}
                    </button>
                  );
                })
              )}
            </div>

            <div className="flex items-center justify-between border-t border-line px-3.5 py-2.5 text-[11px] text-ink-faint">
              <span className="flex items-center gap-2">
                <Keycap>↑↓</Keycap> navigate
              </span>
              <span className="flex items-center gap-2">
                <Keycap>↵</Keycap> open
              </span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
