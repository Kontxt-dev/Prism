"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ConnectorWithState } from "@/lib/types/backend";

const statusStyles = {
  connected: "border-emerald-400/30 bg-emerald-400/[0.06] text-emerald-200/90",
  pending: "border-amber-400/30 bg-amber-400/[0.06] text-amber-200/90",
  error: "border-red-400/30 bg-red-400/[0.06] text-red-200/90",
  disconnected: "border-white/[0.08] bg-white/[0.02] text-white/40",
} as const;

const accentBorder: Record<string, string> = {
  cyan: "hover:border-prism-cyan/30",
  violet: "hover:border-prism-violet/30",
  emerald: "hover:border-emerald-400/30",
  blue: "hover:border-blue-400/30",
  magenta: "hover:border-prism-magenta/30",
  orange: "hover:border-orange-400/30",
};

interface ConnectionCardProps {
  item: ConnectorWithState;
  accent?: string;
  onConnect?: () => void;
  onManage?: () => void;
  onDisconnect?: () => void;
  busy?: boolean;
}

export function ConnectionCard({
  item,
  accent = "cyan",
  onConnect,
  onManage,
  onDisconnect,
  busy,
}: ConnectionCardProps) {
  const { connector, connection } = item;
  const isComingSoon = connector.availability === "coming_soon";
  const status = connection?.status ?? "disconnected";
  const isConnected = status === "connected";
  const isPending = status === "pending";

  return (
    <article
      className={cn(
        "glass-strong flex h-full flex-col rounded-2xl p-6 transition-colors",
        !isComingSoon && accentBorder[accent],
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="font-display text-lg font-semibold text-white">{connector.name}</p>
          <p className="mt-2 text-sm leading-relaxed text-white/45">{connector.description}</p>
        </div>
        {isComingSoon ? (
          <span className="shrink-0 rounded-full border border-white/[0.08] px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider text-white/35">
            Soon
          </span>
        ) : (
          <span
            className={cn(
              "shrink-0 rounded-full border px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider",
              statusStyles[status],
            )}
          >
            {isConnected ? "Connected" : isPending ? "Waiting" : "Not connected"}
          </span>
        )}
      </div>

      {isConnected && connection?.device_name && (
        <p className="mt-4 font-mono text-xs text-white/40">
          Device: {connection.device_name}
        </p>
      )}

      <div className="mt-auto flex flex-wrap gap-2 pt-6">
        {isComingSoon ? (
          <Button disabled className="glass text-white/30">
            Coming soon
          </Button>
        ) : isConnected ? (
          <>
            <Button
              onClick={onManage}
              className="bg-white text-void hover:bg-white/90"
            >
              Manage Bridge
            </Button>
            <Button
              onClick={onDisconnect}
              disabled={busy}
              className="glass text-white/70 hover:text-white"
            >
              Disconnect
            </Button>
          </>
        ) : (
          <Button
            onClick={onConnect}
            disabled={busy || isPending}
            className="bg-white text-void hover:bg-white/90 disabled:opacity-60"
          >
            {isPending ? "Waiting for Bridge…" : busy ? "Starting…" : "Connect now"}
          </Button>
        )}
      </div>
    </article>
  );
}
