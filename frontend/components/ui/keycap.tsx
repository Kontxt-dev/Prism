"use client";

import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

export function Keycap({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return <kbd className={cn("keycap", className)}>{children}</kbd>;
}

/** Platform-aware ⌘K / Ctrl+K label — client-only to avoid hydration mismatch */
export function ModKeycap({ className }: { className?: string }) {
  const [label, setLabel] = useState("⌘K");

  useEffect(() => {
    const isMac = /Mac|iPhone|iPad/.test(navigator.platform);
    setLabel(isMac ? "⌘K" : "Ctrl K");
  }, []);

  return <Keycap className={className}>{label}</Keycap>;
}
