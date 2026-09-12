"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import { AuthFormMotion } from "@/components/auth/auth-brand-panel";
import { useAuth } from "@/components/providers/auth-provider";
import { changePassword, formatApiError } from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

export default function SetPasswordPage() {
  const { user, loading, applySession } = useAuth();
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace("/login");
      return;
    }
    if (!user.must_change_password) {
      router.replace(user.team ? "/app" : "/app/setup-team");
    }
  }, [loading, user, router]);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password.length < 8) {
      setError("Password must be at least 8 characters");
      return;
    }
    if (password !== confirm) {
      setError("Passwords do not match");
      return;
    }
    const token = getStoredSession()?.accessToken;
    if (!token) {
      router.replace("/login");
      return;
    }
    setSubmitting(true);
    try {
      const response = await changePassword(token, "", password);
      applySession(response);
      router.push(response.user.team ? "/app" : "/app/setup-team");
    } catch (err) {
      setError(formatApiError(err, "Could not update password"));
    } finally {
      setSubmitting(false);
    }
  };

  if (loading || !user) {
    return null;
  }

  return (
    <AuthFormMotion from="right" className="w-full">
      <div className="text-center">
        <h1 className="font-display text-[2rem] font-semibold leading-tight tracking-[-0.03em] text-ink sm:text-[2.15rem]">
          Set a new password
        </h1>
        <p className="mt-2.5 text-[13.5px] leading-relaxed text-ink-muted">
          Your account requires a password change before you can continue.
        </p>
      </div>

      <form onSubmit={(e) => void onSubmit(e)} className="mt-9 space-y-5">
        <div>
          <label htmlFor="new-password" className="mb-2 block text-[13px] font-medium text-ink-soft">
            New password
          </label>
          <div className="relative">
            <input
              id="new-password"
              type={showPw ? "text" : "password"}
              autoComplete="new-password"
              required
              minLength={8}
              placeholder="At least 8 characters"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={cn(fieldClassName(), "pr-11")}
            />
            <button
              type="button"
              onClick={() => setShowPw((v) => !v)}
              className="absolute right-3 top-1/2 -translate-y-1/2 p-1 text-ink-faint transition hover:text-ink-muted"
              tabIndex={-1}
              aria-label={showPw ? "Hide password" : "Show password"}
            >
              {showPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>

        <div>
          <label htmlFor="confirm-password" className="mb-2 block text-[13px] font-medium text-ink-soft">
            Confirm password
          </label>
          <input
            id="confirm-password"
            type={showPw ? "text" : "password"}
            autoComplete="new-password"
            required
            minLength={8}
            placeholder="Re-enter password"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className={fieldClassName()}
          />
        </div>

        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 dark:border-red-500/25 dark:bg-red-500/10">
            <p className="text-sm text-red-700 dark:text-red-300">{error}</p>
          </div>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="flex h-12 w-full items-center justify-center rounded-xl bg-ink text-[14px] font-semibold text-canvas shadow-btn transition hover:opacity-90 disabled:opacity-60"
        >
          {submitting ? "Saving…" : "Save password"}
        </button>
      </form>
    </AuthFormMotion>
  );
}

function fieldClassName() {
  return cn(
    "h-12 w-full rounded-xl border-0 bg-elevated px-4 text-[14px] text-ink",
    "placeholder:text-ink-faint outline-none transition",
    "focus:ring-2 focus:ring-ink/10",
  );
}
