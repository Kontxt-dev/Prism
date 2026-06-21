"use client";

import { RequireAuth } from "@/components/auth/auth-shell";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <RequireAuth>
      <div className="min-h-screen bg-void">{children}</div>
    </RequireAuth>
  );
}
