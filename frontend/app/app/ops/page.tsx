"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

/** Ops health is embedded on the dashboard now. */
export default function OpsRedirectPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/app#system-health");
  }, [router]);
  return (
    <div className="flex min-h-[40vh] items-center justify-center text-sm text-ink-muted">
      Taking you to the dashboard…
    </div>
  );
}
