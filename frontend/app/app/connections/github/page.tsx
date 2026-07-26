"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { LoadingState } from "@/components/app/app-shell";

function GitHubRedirectInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    const connected = searchParams.get("connected") === "1";
    router.replace(connected ? "/app/projects?github=connected" : "/app/projects?source=github");
  }, [router, searchParams]);

  return <LoadingState />;
}

/** Repo browsing lives in Projects; this route remains for old links / OAuth. */
export default function GitHubConnectionsRedirectPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <GitHubRedirectInner />
    </Suspense>
  );
}
