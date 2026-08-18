"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

/** Onboarding lives on the dashboard now. */
export default function OnboardingRedirectPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/app");
  }, [router]);
  return (
    <div className="flex min-h-[40vh] items-center justify-center text-sm text-ink-muted">
      Taking you to the dashboard…
    </div>
  );
}
