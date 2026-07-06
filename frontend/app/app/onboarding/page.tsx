"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { LoadingState } from "@/components/app/app-shell";

export default function OnboardingPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace("/app/connections");
  }, [router]);

  return <LoadingState message="Redirecting…" />;
}
