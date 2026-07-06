"use client";

import { AppShell } from "@/components/app/app-shell";
import { RequireAuth } from "@/components/auth/auth-shell";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <RequireAuth>
      <AppShell>{children}</AppShell>
    </RequireAuth>
  );
}
