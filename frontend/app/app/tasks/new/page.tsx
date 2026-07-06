"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { PageHeader } from "@/components/app/app-shell";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { Textarea } from "@/components/ui/textarea";
import { createTask } from "@/lib/api/tasks";
import { formatApiError } from "@/lib/api-client";

export default function NewTaskPage() {
  const router = useRouter();
  const [rawInput, setRawInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rawInput.trim()) return;
    setError(null);
    setSubmitting(true);
    try {
      const task = await createTask(rawInput.trim());
      router.push(`/app/tasks/${task.id}`);
    } catch (err) {
      setError(formatApiError(err, "Could not create task"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Container className="py-10 sm:py-12">
      <PageHeader
        eyebrow="New task"
        title="What do you want to build or fix?"
        description="Describe the work in plain language. Prism will scope it, plan prompt nodes, and keep changes within your budget."
      />

      <form onSubmit={onSubmit} className="mx-auto mt-10 max-w-2xl">
        <div className="glass-strong rounded-2xl p-6 sm:p-8">
          <label
            htmlFor="rawInput"
            className="mb-3 block font-mono text-[10px] uppercase tracking-wider text-white/35"
          >
            Task description
          </label>
          <Textarea
            id="rawInput"
            required
            rows={8}
            placeholder="e.g. Add refresh token support to our JWT auth. Keep changes minimal — inspect auth module first, max 3 files."
            value={rawInput}
            onChange={(e) => setRawInput(e.target.value)}
            className="min-h-[200px] font-mono text-[13px] leading-relaxed"
          />
          <p className="mt-3 text-xs text-white/35">
            Tip: mention constraints, file hints, or how careful you want changes to be.
          </p>

          {error && (
            <p className="mt-4 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
              {error}
            </p>
          )}

          <div className="mt-6 flex gap-3">
            <Button
              type="button"
              onClick={() => router.back()}
              className="glass h-11 flex-1 text-white/70 hover:text-white"
            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={submitting || !rawInput.trim()}
              className="h-11 flex-1 bg-white text-void hover:bg-white/90 disabled:opacity-60"
            >
              {submitting ? "Creating…" : "Create task"}
            </Button>
          </div>
        </div>
      </form>
    </Container>
  );
}
