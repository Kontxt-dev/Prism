"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { createTeam, formatApiError } from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";

export default function SetupTeamPage() {
  const { user, loading, refreshUser } = useAuth();
  const router = useRouter();
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace("/login");
      return;
    }
    if (user.team) {
      router.replace("/app");
    }
  }, [loading, user, router]);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const token = getStoredSession()?.accessToken;
    if (!token) {
      router.replace("/login");
      return;
    }
    const trimmed = name.trim();
    if (!trimmed) {
      setError("Team name is required");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      await createTeam(token, trimmed);
      await refreshUser();
      router.push("/app");
    } catch (err) {
      setError(formatApiError(err, "Could not create team"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Container className="py-8 sm:py-10">
      <PageHeader
        eyebrow="Team"
        title="Create your team"
        description="Kontxt indexes a shared project for everyone on the team. You will be the owner."
      />

      <form
        onSubmit={(e) => void onSubmit(e)}
        className="card-elevated mt-8 max-w-lg space-y-5 p-6"
      >
        <div>
          <label htmlFor="team-name" className="mb-2 block text-[13px] font-medium text-ink-soft">
            Team name
          </label>
          <input
            id="team-name"
            required
            minLength={1}
            maxLength={255}
            placeholder="Acme Engineering"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="premium-input h-11 w-full"
          />
        </div>

        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 dark:border-red-500/25 dark:bg-red-500/10">
            <p className="text-sm text-red-700 dark:text-red-300">{error}</p>
          </div>
        )}

        <Button type="submit" variant="primary" disabled={submitting}>
          {submitting ? "Creating…" : "Create team"}
        </Button>
      </form>
    </Container>
  );
}
