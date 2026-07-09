"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { SynthesizePanel } from "@/components/app/synthesize-panel";
import { StatusBadge } from "@/components/app/status-badge";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { getActiveWorkspace } from "@/lib/api/connections";
import {
  clarifyTask,
  createRun,
  getTask,
  listTaskRuns,
} from "@/lib/api/tasks";
import { formatApiError } from "@/lib/api-client";
import { formatLabel, APPROVAL_MODE_LABELS } from "@/lib/labels";
import type { PromptRun, TaskDetail } from "@/lib/types/backend";

const POLL_STATUSES = new Set([
  "created",
  "parsing",
  "scoping",
  "planning",
  "optimizing",
  "executing",
]);

export default function TaskDetailPage() {
  const params = useParams();
  const router = useRouter();
  const taskId = params.id as string;

  const [task, setTask] = useState<TaskDetail | null>(null);
  const [runs, setRuns] = useState<PromptRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [approvalMode, setApprovalMode] = useState("step");
  const [projectId, setProjectId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [taskData, runData, workspace] = await Promise.all([
        getTask(taskId),
        listTaskRuns(taskId),
        getActiveWorkspace().catch(() => null),
      ]);
      setTask(taskData);
      setRuns(runData);
      setProjectId(taskData.project_id ?? workspace?.project_id ?? null);
      setError(null);
    } catch (err) {
      setError(formatApiError(err, "Could not load task"));
    } finally {
      setLoading(false);
    }
  }, [taskId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!task || !POLL_STATUSES.has(task.status)) return;

    const interval = setInterval(() => {
      void getTask(taskId)
        .then(setTask)
        .catch(() => {});
    }, 2500);

    return () => clearInterval(interval);
  }, [task?.status, taskId]);

  const submitClarification = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!task?.parsed_intent) return;
    setSubmitting(true);
    setActionError(null);
    try {
      await clarifyTask(taskId, answers);
      setAnswers({});
      await load();
    } catch (err) {
      setActionError(formatApiError(err, "Could not submit answers"));
    } finally {
      setSubmitting(false);
    }
  };

  const startRun = async () => {
    setSubmitting(true);
    setActionError(null);
    try {
      const run = await createRun(taskId, { approval_mode: approvalMode });
      router.push(`/app/runs/${run.id}`);
    } catch (err) {
      setActionError(formatApiError(err, "Could not start run"));
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) return <LoadingState message="Loading task…" />;
  if (error || !task) {
    return (
      <Container className="py-12">
        <p className="text-red-200/90">{error ?? "Task not found"}</p>
        <Link href="/app" className="mt-4 inline-block text-sm text-prism-cyan/80">
          ← Back to dashboard
        </Link>
      </Container>
    );
  }

  const intent = task.parsed_intent;
  const needsClarification =
    task.status === "clarifying" && intent && intent.missing_info.length > 0;

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="Task"
        title={intent?.goal ?? "Your task"}
        description={task.raw_input}
        action={<StatusBadge status={task.status} kind="task" />}
      />

      {task.error_message && (
        <div className="mt-6 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
          {task.error_message}
        </div>
      )}

      {needsClarification && (
        <form onSubmit={submitClarification} className="mt-10">
          <div className="glass-strong rounded-2xl p-6 sm:p-8">
            <p className="font-mono text-[10px] uppercase tracking-wider text-amber-200/60">
              Clarification needed
            </p>
            <p className="mt-2 text-sm text-white/55">
              Answer a few questions so Prism can scope this work accurately.
            </p>
            <div className="mt-6 space-y-5">
              {intent.missing_info.map((question) => (
                <div key={question}>
                  <label className="mb-2 block text-sm font-medium text-white/80">
                    {question}
                  </label>
                  <Input
                    required
                    placeholder="Your answer"
                    value={answers[question] ?? ""}
                    onChange={(e) =>
                      setAnswers((prev) => ({ ...prev, [question]: e.target.value }))
                    }
                  />
                </div>
              ))}
            </div>
            {actionError && (
              <p className="mt-4 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
                {actionError}
              </p>
            )}
            <Button
              type="submit"
              disabled={submitting}
              className="mt-6 bg-white text-void hover:bg-white/90 disabled:opacity-60"
            >
              {submitting ? "Submitting…" : "Submit answers"}
            </Button>
          </div>
        </form>
      )}

      {intent && !needsClarification && (
        <div className="mt-10 grid gap-4 lg:grid-cols-2">
          <div className="glass-strong rounded-2xl p-6">
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
              Parsed intent
            </p>
            <dl className="mt-4 space-y-3 text-sm">
              <Row label="Goal" value={intent.goal} />
              <Row label="Type" value={intent.task_type} />
              <Row label="Domain" value={intent.domain} />
              <Row label="Complexity" value={`${intent.complexity} / 5`} />
              <Row
                label="Requires codebase"
                value={intent.requires_codebase ? "Yes" : "No"}
              />
              {intent.suggested_model && (
                <Row label="Suggested model" value={intent.suggested_model} />
              )}
            </dl>
            {intent.sub_goals.length > 0 && (
              <div className="mt-5">
                <p className="font-mono text-[10px] uppercase tracking-wider text-white/30">
                  Sub-goals
                </p>
                <ul className="mt-2 space-y-1.5">
                  {intent.sub_goals.map((g) => (
                    <li key={g} className="text-sm text-white/60">
                      · {g}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          {Object.keys(intent.clarifications).length > 0 && (
            <div className="glass-strong rounded-2xl p-6">
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
                Clarifications
              </p>
              <dl className="mt-4 space-y-3">
                {Object.entries(intent.clarifications).map(([q, a]) => (
                  <div key={q} className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-4 py-3">
                    <dt className="text-xs text-white/40">{q}</dt>
                    <dd className="mt-1 text-sm text-white/75">{a}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
        </div>
      )}

      <div className="mt-10 glass-strong rounded-2xl p-6 sm:p-8">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
          Generate prompt
        </p>
        <p className="mt-2 text-sm text-white/50">
          One Gemini call — scoped, paste-ready prompt for Cursor with exact file targets.
        </p>
        <div className="mt-5">
          <SynthesizePanel
            projectId={projectId}
            taskText={task.raw_input}
            taskType={intent?.task_type === "bugfix" ? "fix" : "feature"}
          />
        </div>
      </div>

      <div className="mt-10 glass-strong rounded-2xl p-6 sm:p-8">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
              Start a run
            </p>
            <p className="mt-2 text-sm text-white/50">
              Bootstrap scope policy from your preferences and begin prompt planning.
            </p>
          </div>
          <div className="flex w-full flex-col gap-3 sm:w-auto sm:flex-row sm:items-center">
            <Select
              value={approvalMode}
              onChange={(e) => setApprovalMode(e.target.value)}
              className="sm:w-44"
            >
              {Object.entries(APPROVAL_MODE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
            <Button
              onClick={() => void startRun()}
              disabled={submitting}
              className="bg-white text-void hover:bg-white/90 disabled:opacity-60"
            >
              {submitting ? "Starting…" : "Start run"}
            </Button>
          </div>
        </div>
        {actionError && !needsClarification && (
          <p className="mt-4 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
            {actionError}
          </p>
        )}
      </div>

      {runs.length > 0 && (
        <div className="mt-10">
          <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Runs</p>
          <div className="mt-4 space-y-3">
            {runs.map((run) => (
              <Link
                key={run.id}
                href={`/app/runs/${run.id}`}
                className="glass-strong flex items-center justify-between rounded-xl px-5 py-4 transition hover:border-white/[0.14]"
              >
                <div>
                  <p className="font-mono text-xs text-white/40">
                    {new Date(run.created_at).toLocaleString()}
                  </p>
                  <p className="mt-1 text-sm text-white/70">
                    {formatLabel(APPROVAL_MODE_LABELS, run.approval_mode)} approval
                  </p>
                </div>
                <StatusBadge status={run.status} kind="run" />
              </Link>
            ))}
          </div>
        </div>
      )}

      <div className="mt-10 rounded-2xl border border-white/[0.06] bg-white/[0.02] p-5">
        <p className="font-mono text-[10px] uppercase tracking-wider text-white/25">Raw input</p>
        <p className="mt-2 whitespace-pre-wrap font-mono text-[13px] leading-relaxed text-white/45">
          {task.raw_input}
        </p>
      </div>
    </Container>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-4 border-b border-white/[0.04] pb-2">
      <dt className="text-white/40">{label}</dt>
      <dd className="text-right capitalize text-white/75">{value}</dd>
    </div>
  );
}
