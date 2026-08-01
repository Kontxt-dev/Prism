"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

/** Activity is folded into Sessions (injected prompt viewer lives there). */
export default function ActivityRedirectPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/app/sessions");
  }, [router]);
  return (
    <div className="flex min-h-[40vh] items-center justify-center text-sm text-ink-muted">
      Redirecting to Sessions…
    </div>
  );
}
