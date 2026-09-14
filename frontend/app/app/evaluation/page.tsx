"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  ApiError,
  cancelEvalRun,
  createEvalRun,
  evalFindingChat,
  evalFindingEnhance,
  formatApiError,
  getEvalRun,
  getEvalTeamReport,
  getLatestEvalRun,
  getOverlayStatus,
  listEvalFindings,
  listProjects,
  publishEvalRun,
  triageEvalFinding,
  type EvalFinding,
  type EvalRun,
  type EvalScope,
  type OverlayStatus,
  type Project,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

const PROJECT_STORAGE_KEY = "prism_chat_project_id";
const EVAL_RUN_STORAGE_PREFIX = "prism_eval_last_run_";
const EVAL_TEAM_RUN_STORAGE_PREFIX = "prism_eval_team_run_";

function loc(finding: EvalFinding): string {
  const span = finding.evidence?.[0];
  if (!span) return "";
  return `${span.path}:${span.start_line}`;
}

function testsNoteCopy(note?: string): string | null {
  if (!note) return null;
  if (note === "timeout") return "Tests timed out — that is not a pass and mutation did not run.";
  if (note === "collected_empty") return "No tests were collected — that is not a pass.";
  if (note === "passed_empty") return "The test runner reported ok with an empty suite — not a pass.";
  if (note === "failed_unmapped") return "Tests failed but the output did not map to an indexed path:line.";
  if (note === "skipped") return "No test recipe was found; live tests were skipped.";
  if (note === "flaky") return "Test results disagreed across two runs — treated as unknown.";
  if (note === "not_run" || note === "tests_unavailable") return "Tests did not run.";
  return `Tests: ${note}`;
}

export default function EvaluationPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <EvaluationPageInner />
    </Suspense>
  );
}

function EvaluationPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const role = user?.team?.role ?? "owner";
  const canEntire = role === "owner" || role === "admin" || !user?.team;
  const isViewer = role === "viewer";

  const initialTab = searchParams.get("tab") === "team" ? "team" : "my_changes";
  const [tab, setTab] = useState<"my_changes" | "team">(initialTab);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<string | null>(null);

  // Sub-tab isolated states
  const [myRun, setMyRun] = useState<EvalRun | null>(null);
  const [myFindings, setMyFindings] = useState<EvalFinding[]>([]);
  const [teamRun, setTeamRun] = useState<EvalRun | null>(null);
  const [teamFindings, setTeamFindings] = useState<EvalFinding[]>([]);

  // Active run & findings derived from current tab
  const run = tab === "team" ? teamRun : myRun;
  const findings = tab === "team" ? teamFindings : myFindings;

  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [area, setArea] = useState("");
  const [verdict, setVerdict] = useState("");
  const [severity, setSeverity] = useState("");
  const [pathPrefix, setPathPrefix] = useState("");
  const [workKey, setWorkKey] = useState("");
  const [liveSource, setLiveSource] = useState("");
  const [thisDiff, setThisDiff] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [headRef, setHeadRef] = useState("");
  const [overlay, setOverlay] = useState<OverlayStatus | null>(null);

  // Helper to sync run/tab to URL and localStorage
  const syncToUrl = useCallback(
    (currentTab: "my_changes" | "team", currentRunId?: string | null) => {
      const params = new URLSearchParams();
      if (projectId) params.set("project", projectId);
      if (currentTab === "team") {
        params.set("tab", "team");
      }
      if (currentRunId) {
        params.set("run", currentRunId);
      }
      const query = params.toString();
      const target = query ? `/app/evaluation?${query}` : "/app/evaluation";
      router.replace(target);
    },
    [projectId, router],
  );

  useEffect(() => {
    if (!accessToken) return;
    listProjects(accessToken)
      .then((list) => {
        setProjects(list);
        const urlProject = searchParams.get("project");
        const stored = typeof window !== "undefined" ? localStorage.getItem(PROJECT_STORAGE_KEY) : null;
        const candidate = urlProject || stored;
        const fallback = candidate && list.some((p) => p.id === candidate) ? candidate : list[0]?.id ?? null;
        setProjectId(fallback);
      })
      .catch((err) => setError(formatApiError(err, "Failed to load projects")));
  }, [accessToken, searchParams]);

  useEffect(() => {
    if (!accessToken || !projectId) {
      setOverlay(null);
      return;
    }
    getOverlayStatus(accessToken, projectId)
      .then(setOverlay)
      .catch(() => setOverlay(null));
  }, [accessToken, projectId]);

  const project = useMemo(
    () => projects.find((p) => p.id === projectId) ?? null,
    [projects, projectId],
  );

  const stale =
    Boolean(run?.summary?.index_drift) ||
    (run?.status === "completed" &&
      project != null &&
      run.index_generation != null &&
      project.index_generation !== run.index_generation);

  const loadFindings = useCallback(
    async (runId: string, targetTab: "my_changes" | "team" = tab, next?: string | null, append = false) => {
      if (!accessToken || !projectId) return;
      const page = await listEvalFindings(accessToken, projectId, runId, {
        limit: 50,
        cursor: next ?? undefined,
        area: area || undefined,
        verdict: verdict || undefined,
        severity: severity || undefined,
        path_prefix: pathPrefix.trim() || undefined,
        work_key: workKey.trim() || undefined,
        this_diff: thisDiff || undefined,
        live_source: liveSource || undefined,
      });
      if (targetTab === "team") {
        setTeamFindings((prev) => (append ? [...prev, ...page.items] : page.items));
      } else {
        setMyFindings((prev) => (append ? [...prev, ...page.items] : page.items));
      }
      setCursor(page.next_cursor);
    },
    [accessToken, projectId, area, verdict, severity, pathPrefix, workKey, thisDiff, liveSource, tab],
  );

  // Restore latest / saved run for "my_changes"
  const restoredRef = useRef<string | null>(null);
  useEffect(() => {
    if (!accessToken || !projectId) return;
    const restoreKey = `${projectId}:my_changes`;
    if (restoredRef.current === restoreKey) return;
    restoredRef.current = restoreKey;

    const urlRunId = searchParams.get("run");
    const storedRunId =
      typeof window !== "undefined"
        ? localStorage.getItem(`${EVAL_RUN_STORAGE_PREFIX}${projectId}`)
        : null;
    const targetRunId = urlRunId || storedRunId;

    if (targetRunId) {
      getEvalRun(accessToken, projectId, targetRunId)
        .then((fetched) => {
          setMyRun(fetched);
          if (typeof window !== "undefined") {
            localStorage.setItem(`${EVAL_RUN_STORAGE_PREFIX}${projectId}`, fetched.id);
          }
        })
        .catch(() => {
          // If stored run is invalid, fallback to latest backend run
          getLatestEvalRun(accessToken, projectId, "my_changes")
            .then((latest) => {
              if (latest) {
                setMyRun(latest);
                if (typeof window !== "undefined") {
                  localStorage.setItem(`${EVAL_RUN_STORAGE_PREFIX}${projectId}`, latest.id);
                }
              }
            })
            .catch(() => undefined);
        });
    } else {
      getLatestEvalRun(accessToken, projectId, "my_changes")
        .then((latest) => {
          if (latest) {
            setMyRun(latest);
            if (typeof window !== "undefined") {
              localStorage.setItem(`${EVAL_RUN_STORAGE_PREFIX}${projectId}`, latest.id);
            }
          }
        })
        .catch(() => undefined);
    }
  }, [accessToken, projectId, searchParams]);

  // When myRun changes, keep URL and localStorage in sync
  useEffect(() => {
    if (!myRun || !projectId) return;
    if (typeof window !== "undefined") {
      localStorage.setItem(`${EVAL_RUN_STORAGE_PREFIX}${projectId}`, myRun.id);
    }
    if (tab === "my_changes") {
      syncToUrl("my_changes", myRun.id);
    }
  }, [myRun, projectId, tab, syncToUrl]);

  // Load findings when active completed run is ready or filters change
  useEffect(() => {
    if (!run || run.status !== "completed") return;
    void loadFindings(run.id, tab);
  }, [run?.id, run?.status, tab, loadFindings]);

  // Poll in-progress run
  useEffect(() => {
    if (!accessToken || !projectId || !run) return;
    if (run.status !== "queued" && run.status !== "running") return;
    const timer = setInterval(() => {
      getEvalRun(accessToken, projectId, run.id)
        .then((updated) => {
          if (tab === "team") {
            setTeamRun(updated);
          } else {
            setMyRun(updated);
          }
        })
        .catch(() => undefined);
    }, 2000);
    return () => clearInterval(timer);
  }, [accessToken, projectId, run, tab]);

  const startRun = async (scope: EvalScope, force = false) => {
    if (!accessToken || !projectId) return;
    setError(null);
    setLoading(true);
    try {
      const created = await createEvalRun(accessToken, projectId, {
        scope,
        force,
        head_ref: scope === "my_changes" && headRef.trim() ? headRef.trim() : undefined,
      });
      if (scope === "entire_project") {
        setTeamRun(created);
        setTeamFindings([]);
      } else {
        setMyRun(created);
        setMyFindings([]);
      }
      setSelected(new Set());
    } catch (err) {
      setError(formatApiError(err, "Failed to start eval"));
    } finally {
      setLoading(false);
    }
  };

  const loadTeam = useCallback(async () => {
    if (!accessToken || !projectId) return;
    try {
      // First try to load the published team report
      const report = await getEvalTeamReport(accessToken, projectId);
      setTeamRun(report.run);
      setTeamFindings(report.findings);
      setCursor(null);
      if (typeof window !== "undefined") {
        localStorage.setItem(`${EVAL_TEAM_RUN_STORAGE_PREFIX}${projectId}`, report.run.id);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        // Fallback: Check if there's a stored or latest entire_project run
        const storedTeamRunId =
          typeof window !== "undefined"
            ? localStorage.getItem(`${EVAL_TEAM_RUN_STORAGE_PREFIX}${projectId}`)
            : null;
        if (storedTeamRunId) {
          try {
            const fetched = await getEvalRun(accessToken, projectId, storedTeamRunId);
            setTeamRun(fetched);
            if (fetched.status === "completed") {
              void loadFindings(fetched.id, "team");
            }
            return;
          } catch {
            // Stored run failed, try latest
          }
        }
        try {
          const latest = await getLatestEvalRun(accessToken, projectId, "entire_project");
          if (latest) {
            setTeamRun(latest);
            if (typeof window !== "undefined") {
              localStorage.setItem(`${EVAL_TEAM_RUN_STORAGE_PREFIX}${projectId}`, latest.id);
            }
            if (latest.status === "completed") {
              void loadFindings(latest.id, "team");
            }
            return;
          }
        } catch {
          // No latest entire project run
        }
        setTeamRun(null);
        setTeamFindings([]);
        return;
      }
      setError(formatApiError(err, "Failed to load team report"));
    }
  }, [accessToken, projectId, loadFindings]);

  // When teamRun changes, keep localStorage and URL in sync
  useEffect(() => {
    if (!teamRun || !projectId) return;
    if (typeof window !== "undefined") {
      localStorage.setItem(`${EVAL_TEAM_RUN_STORAGE_PREFIX}${projectId}`, teamRun.id);
    }
    if (tab === "team") {
      syncToUrl("team", teamRun.id);
    }
  }, [teamRun, projectId, tab, syncToUrl]);

  // When switching tabs, clear transient errors and sync URL
  useEffect(() => {
    setError(null);
    if (tab === "team") {
      void loadTeam();
      syncToUrl("team", teamRun?.id);
    } else {
      syncToUrl("my_changes", myRun?.id);
    }
  }, [tab, projectId, loadTeam, syncToUrl, myRun?.id, teamRun?.id]);

  const onChat = async (finding: EvalFinding) => {
    if (!accessToken || !projectId) return;
    try {
      const res = await evalFindingChat(accessToken, projectId, finding.id);
      router.push(
        `/app/chat?project=${projectId}&mode=chat&conversation=${res.conversation_id}&eval_reply=1`,
      );
    } catch (err) {
      setError(formatApiError(err, "Failed to open Chat"));
    }
  };

  const onEnhance = async (finding: EvalFinding) => {
    if (!accessToken || !projectId) return;
    try {
      const extras = [...selected].filter((id) => id !== finding.id);
      const res = await evalFindingEnhance(
        accessToken,
        projectId,
        finding.id,
        extras.length ? [finding.id, ...extras] : undefined,
      );
      router.push(
        `/app/chat?project=${projectId}&mode=enhance&conversation=${res.conversation_id}&autogen=1`,
      );
    } catch (err) {
      setError(formatApiError(err, "Failed to open Enhance"));
    }
  };

  if (!accessToken) {
    return (
      <Container className="py-10">
        <p className="text-ink-muted">Sign in to run App Eval.</p>
      </Container>
    );
  }

  const failCount = run?.summary?.counts?.fail ?? 0;
  const unknownCount = run?.summary?.counts?.unknown ?? 0;
  const running = run?.status === "queued" || run?.status === "running";

  return (
    <Container className="py-8">
      <PageHeader
        eyebrow="App"
        title="Eval"
        description="Catch silent 500s, broken flows, and placeholder data after an agent says the work is done. Zero fail cards is not a pass."
      />

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <select
          value={projectId ?? ""}
          onChange={(e) => {
            const nextProj = e.target.value;
            setProjectId(nextProj);
            localStorage.setItem(PROJECT_STORAGE_KEY, nextProj);
            restoredRef.current = null;
            setMyRun(null);
            setMyFindings([]);
            setTeamRun(null);
            setTeamFindings([]);
          }}
          className="premium-input h-9 min-w-[12rem] text-[13px]"
        >
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <div className="tab-list shadow-card" data-cols="2" style={{ ["--tab-i" as string]: tab === "my_changes" ? 0 : 1 }}>
          <span className="tab-pill" aria-hidden />
          <button
            type="button"
            className={cn("tab-trigger", tab === "my_changes" && "tab-trigger-active")}
            onClick={() => setTab("my_changes")}
          >
            My changes
          </button>
          <button
            type="button"
            className={cn("tab-trigger", tab === "team" && "tab-trigger-active")}
            onClick={() => setTab("team")}
          >
            Team report
          </button>
        </div>
      </div>

      {project && project.index_status !== "ready_semantic" && (
        <p className="mt-4 rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink-muted">
          Index this project to <span className="text-ink">ready_semantic</span> before running Eval.
        </p>
      )}

      {stale && (
        <div className="mt-4 flex items-center justify-between rounded-lg border border-amber-300/60 bg-amber-50 px-4 py-3 text-[13px] text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          <span>Stale — the index moved since this run. Re-run to judge current files.</span>
          {!isViewer && (
            <Button size="sm" onClick={() => void startRun(tab === "team" ? "entire_project" : "my_changes", true)}>
              Re-run
            </Button>
          )}
        </div>
      )}

      {error && (
        <p className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-[13px] text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
          {error}
        </p>
      )}

      {run?.status === "failed" && (
        <p className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-[13px] text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
          Eval failed{run.error_text ? `: ${run.error_text}` : "."}
        </p>
      )}

      {run?.status === "cancelled" && (
        <p className="mt-4 text-[13px] text-ink-muted">This eval run was cancelled.</p>
      )}

      <div className="mt-4 flex flex-wrap gap-2">
        {tab === "my_changes" && !isViewer && (
          <>
            <input
              value={headRef}
              onChange={(e) => setHeadRef(e.target.value)}
              placeholder={overlay ? "Branch (optional)" : "Feature branch (if no agent/overlay)"}
              className="premium-input h-9 min-w-[14rem] text-[13px]"
              aria-label="Git branch for my-changes eval"
            />
            <Button disabled={loading || running} onClick={() => void startRun("my_changes")}>
              Run my changes
            </Button>
            {running && (
              <Button variant="ghost" onClick={() => run && accessToken && projectId && cancelEvalRun(accessToken, projectId, run.id).then(setMyRun)}>
                Cancel
              </Button>
            )}
          </>
        )}
        {tab === "team" && canEntire && !isViewer && (
          <>
            <Button disabled={loading || running} onClick={() => void startRun("entire_project")}>
              Run entire project
            </Button>
            {run?.status === "completed" && run.scope === "entire_project" && !run.published_at && (
              <Button
                variant="ghost"
                onClick={() =>
                  accessToken && projectId && publishEvalRun(accessToken, projectId, run.id).then(setTeamRun)
                }
              >
                Publish as team report
              </Button>
            )}
          </>
        )}
        {tab === "team" && !canEntire && (
          <p className="text-[13px] text-ink-muted">Entire-project eval is owner/admin only. Viewers can read a published report.</p>
        )}
      </div>

      {running && (
        <p className="mt-4 text-[13px] text-ink-muted">
          Running… stage {run?.progress?.stage ?? "queued"}
        </p>
      )}

      {run?.summary?.empty_diff && (
        <p className="mt-4 text-[13px] text-ink-muted">
          No unmerged files vs `{run.base_ref}`.
        </p>
      )}

      {run?.summary?.cached && (
        <p className="mt-2 text-[12px] text-ink-faint">Returned a cached run for this snapshot.</p>
      )}

      {run?.status === "completed" && (
        <div className="mt-6 grid gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-line bg-surface px-4 py-3 shadow-card">
            <p className="text-[11px] text-ink-faint">Fail cards</p>
            <p className="mt-1 text-[22px] font-semibold tabular-nums">{failCount}</p>
          </div>
          <div className="rounded-xl border border-line bg-surface px-4 py-3 shadow-card">
            <p className="text-[11px] text-ink-faint">Unknown cards</p>
            <p className="mt-1 text-[22px] font-semibold tabular-nums">{unknownCount}</p>
          </div>
          <div className="rounded-xl border border-line bg-surface px-4 py-3 shadow-card">
            <p className="text-[11px] text-ink-faint">Judged files</p>
            <p className="mt-1 text-[22px] font-semibold tabular-nums">
              {run.summary.judged_files ?? 0}
              <span className="text-[13px] font-normal text-ink-muted">
                {" "}
                of {run.summary.source_files ?? "?"}
              </span>
            </p>
          </div>
        </div>
      )}

      {run?.status === "completed" && failCount === 0 && (
        <p className="mt-4 rounded-lg border border-line bg-elevated px-4 py-3 text-[13px] text-ink">
          Nothing we could prove — not a pass.
        </p>
      )}

      {run?.summary?.live_available === false && (
        <p className="mt-2 text-[12px] text-ink-muted">Desktop agent offline — live probes skipped.</p>
      )}

      {testsNoteCopy(run?.summary?.tests_note) && run?.status === "completed" && (
        <p className="mt-2 text-[12px] text-ink-muted">{testsNoteCopy(run?.summary?.tests_note)}</p>
      )}

      {run?.summary?.budget_hit && (
        <p className="mt-2 text-[12px] text-ink-muted">
          LLM budget hit before every candidate was judged. Leftovers are unknown cards, not a pass.
        </p>
      )}

      {(run?.summary?.oracles_skipped?.length ?? 0) > 0 && (
        <p className="mt-2 text-[12px] text-ink-muted">
          Live oracles skipped: {run?.summary?.oracles_skipped?.join(", ")}.
        </p>
      )}

      {run?.summary?.perf?.test_wall_ms != null && (
        <p className="mt-2 text-[12px] text-ink-muted">
          Tests {run.summary.perf.test_wall_ms}ms
          {run.summary.perf.last_test_wall_ms != null
            ? ` vs last ${run.summary.perf.last_test_wall_ms}ms`
            : ""}
          {run.summary.perf.http_p95_ms != null ? ` · HTTP p95 ${run.summary.perf.http_p95_ms}ms` : ""}.
        </p>
      )}

      {(run?.summary?.unparsed_languages?.length ?? 0) > 0 && (
        <p className="mt-2 text-[12px] text-ink-muted">
          Unparsed languages: {run?.summary?.unparsed_languages?.join(", ")}
        </p>
      )}

      {run?.status === "completed" && (
        <div className="mt-6 flex flex-wrap gap-2">
          <select value={area} onChange={(e) => setArea(e.target.value)} className="premium-input h-9 text-[12px]">
            <option value="">All areas</option>
            {["honesty", "contract", "tests", "architecture", "security", "live", "mutation"].map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
          <select value={verdict} onChange={(e) => setVerdict(e.target.value)} className="premium-input h-9 text-[12px]">
            <option value="">All verdicts</option>
            <option value="fail">fail</option>
            <option value="unknown">unknown</option>
          </select>
          <select value={severity} onChange={(e) => setSeverity(e.target.value)} className="premium-input h-9 text-[12px]">
            <option value="">All severities</option>
            {["critical", "high", "medium", "low", "info"].map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <input
            value={pathPrefix}
            onChange={(e) => setPathPrefix(e.target.value)}
            placeholder="Path prefix"
            className="premium-input h-9 w-40 text-[12px]"
          />
          <input
            value={workKey}
            onChange={(e) => setWorkKey(e.target.value)}
            placeholder="Work key"
            className="premium-input h-9 w-36 text-[12px]"
          />
          <label className="flex items-center gap-2 text-[12px] text-ink-muted">
            <input type="checkbox" checked={thisDiff} onChange={(e) => setThisDiff(e.target.checked)} />
            This diff
          </label>
          <select value={liveSource} onChange={(e) => setLiveSource(e.target.value)} className="premium-input h-9 text-[12px]">
            <option value="">All live sources</option>
            {["typecheck", "tests", "hang", "race", "fuzz", "http", "cli", "perf"].map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
      )}

      <div className="mt-6 grid gap-3 md:grid-cols-2">
        {tab === "team" && !teamRun && !loading && !error && (
          <p className="col-span-full text-[13px] text-ink-muted">
            No published team report yet. Run an entire-project eval or publish a completed run to share findings with your team.
          </p>
        )}
        {run?.status === "completed" && findings.length === 0 && (
          <p className="col-span-full text-[13px] text-ink-muted">
            {area || verdict || severity || pathPrefix || workKey || liveSource || thisDiff
              ? "No findings match filters."
              : "No finding cards. Zero fail is not a pass."}
          </p>
        )}
        {findings.map((f) => (
          <article key={f.id} className="rounded-xl border border-line bg-surface p-4 shadow-card">
            <div className="flex items-start justify-between gap-2">
              <div>
                <p className="text-[11px] uppercase tracking-wide text-ink-faint">
                  {f.severity} · {f.area} · {f.verdict}
                  {f.live_source ? ` · ${f.live_source}` : ""}
                  {f.signal ? ` · ${f.signal}` : ""}
                  {f.regression === "known_open" ? " · known open" : ""}
                </p>
                <h3 className="mt-1 text-[15px] font-semibold text-ink">{f.title}</h3>
                <p className="mt-1 font-mono text-[12px] text-ink-muted">{loc(f)}</p>
              </div>
              <input
                type="checkbox"
                checked={selected.has(f.id)}
                onChange={(e) => {
                  setSelected((prev) => {
                    const next = new Set(prev);
                    if (e.target.checked) next.add(f.id);
                    else next.delete(f.id);
                    return next;
                  });
                }}
                aria-label="Select for Enhance"
              />
            </div>
            <p className="mt-3 line-clamp-4 text-[13px] text-ink-soft">{f.body}</p>
            <p className="mt-2 text-[12px] text-ink-muted">Verify: {f.how_to_verify}</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {!isViewer && (
                <>
                  <Button size="sm" variant="ghost" onClick={() => void onChat(f)}>
                    Ask in Chat
                  </Button>
                  <Button size="sm" onClick={() => void onEnhance(f)}>
                    Fix in Enhance
                  </Button>
                  <select
                    className="premium-input h-8 text-[12px]"
                    value={f.triage_status}
                    onChange={(e) => {
                      if (!accessToken || !projectId) return;
                      void triageEvalFinding(accessToken, projectId, f.id, {
                        status: e.target.value as "open" | "false_positive" | "wontfix",
                      }).then((updated) => {
                        const updater = (prev: EvalFinding[]) => prev.map((x) => (x.id === updated.id ? updated : x));
                        if (tab === "team") {
                          setTeamFindings(updater);
                        } else {
                          setMyFindings(updater);
                        }
                      });
                    }}
                  >
                    <option value="open">open</option>
                    <option value="false_positive">false positive</option>
                    <option value="wontfix">wontfix</option>
                  </select>
                </>
              )}
            </div>
          </article>
        ))}
      </div>

      {cursor && run && (
        <div className="mt-6">
          <Button variant="ghost" onClick={() => void loadFindings(run.id, tab, cursor, true)}>
            Load more
          </Button>
        </div>
      )}
    </Container>
  );
}