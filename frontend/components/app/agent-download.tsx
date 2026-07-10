"use client";

import { useEffect, useMemo, useState } from "react";
import { Download, HardDrive, Loader2, Monitor } from "lucide-react";
import { formatApiError, getAgentReleases, type AgentPlatform, type AgentReleaseResponse } from "@/lib/api";

const PLATFORM_LABELS: Record<AgentPlatform, string> = {
  "windows-amd64": "Windows",
  "darwin-arm64": "macOS (Apple Silicon)",
  "darwin-amd64": "macOS (Intel)",
  "linux-amd64": "Linux",
};

function detectPlatform(): AgentPlatform | null {
  if (typeof window === "undefined") return null;
  const ua = navigator.userAgent;
  const platform = (navigator.platform ?? "").toLowerCase();
  if (/win/i.test(ua) || platform.includes("win")) return "windows-amd64";
  if (/mac/i.test(ua) || platform.includes("mac")) {
    return platform.includes("intel") || ua.includes("Intel") ? "darwin-amd64" : "darwin-arm64";
  }
  if (/linux/i.test(ua) || platform.includes("linux")) return "linux-amd64";
  return null;
}

interface AgentDownloadProps {
  compact?: boolean;
}

export function AgentDownload({ compact = false }: AgentDownloadProps) {
  const [release, setRelease] = useState<AgentReleaseResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const detected = useMemo(() => detectPlatform(), []);

  useEffect(() => {
    let cancelled = false;
    void getAgentReleases()
      .then((data) => {
        if (!cancelled) setRelease(data);
      })
      .catch((err) => {
        if (!cancelled) setError(formatApiError(err, "Could not load agent downloads"));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const primary = detected
    ? release?.artifacts.find((a) => a.platform === detected && a.available)
    : undefined;

  const available = release?.artifacts.filter((a) => a.available) ?? [];

  if (loading) {
    return (
      <div className="flex items-center gap-2 text-sm text-white/45">
        <Loader2 className="h-4 w-4 animate-spin" />
        Checking downloads…
      </div>
    );
  }

  if (error) {
    return (
      <p className="text-sm text-amber-200/80">
        {error}. Build locally with <code className="text-cyan-200/70">scripts/build-agent.ps1</code>.
      </p>
    );
  }

  if (primary?.download_url) {
    return (
      <div className={compact ? "space-y-3" : "space-y-4"}>
        <a
          href={primary.download_url}
          download={primary.filename}
          className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-cyan-500/20 px-5 text-sm font-medium text-cyan-100 transition-all duration-300 hover:bg-cyan-500/30"
        >
          <Download className="h-4 w-4" />
          Download for {PLATFORM_LABELS[primary.platform as AgentPlatform] ?? primary.platform}
        </a>
        {release?.version && (
          <p className="font-mono text-[11px] text-white/35">
            v{release.version}
            {release.released_at ? ` · ${release.released_at}` : ""}
          </p>
        )}
        {!compact && available.length > 1 && (
          <OtherPlatforms artifacts={available} current={primary.platform} />
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <p className="text-sm text-white/45">
        Installers are not hosted yet for your platform. Build from source on this machine:
      </p>
      <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4 font-mono text-[11px] text-white/50">
        <p>cd agent</p>
        <p>go mod tidy</p>
        <p>wails build</p>
      </div>
      {detected && (
        <p className="text-xs text-white/35">
          Detected: {PLATFORM_LABELS[detected] ?? detected}
        </p>
      )}
      {available.length > 0 && (
        <OtherPlatforms artifacts={available} />
      )}
    </div>
  );
}

function OtherPlatforms({
  artifacts,
  current,
}: {
  artifacts: AgentReleaseResponse["artifacts"];
  current?: string;
}) {
  const others = artifacts.filter((a) => a.platform !== current);
  if (others.length === 0) return null;

  return (
    <div className="space-y-2">
      <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Other platforms</p>
      <ul className="space-y-2">
        {others.map((artifact) => (
          <li key={artifact.platform}>
            {artifact.download_url ? (
              <a
                href={artifact.download_url}
                download={artifact.filename}
                className="inline-flex items-center gap-2 text-sm text-cyan-200/80 hover:text-cyan-100"
              >
                <HardDrive className="h-3.5 w-3.5" />
                {PLATFORM_LABELS[artifact.platform as AgentPlatform] ?? artifact.platform}
              </a>
            ) : (
              <span className="inline-flex items-center gap-2 text-sm text-white/35">
                <Monitor className="h-3.5 w-3.5" />
                {PLATFORM_LABELS[artifact.platform as AgentPlatform] ?? artifact.platform} — not available
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
