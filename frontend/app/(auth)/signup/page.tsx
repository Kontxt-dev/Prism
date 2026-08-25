"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Check, Eye, EyeOff } from "lucide-react";
import { AuthFormMotion } from "@/components/auth/auth-brand-panel";
import { RedirectIfAuthed } from "@/components/auth/auth-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { authContent } from "@/config/site";
import { formatApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

type Step = "credentials" | "profile" | "terms";

const STEPS: Step[] = ["credentials", "profile", "terms"];

const STEP_LABELS: Record<Step, string> = {
  credentials: "Credentials",
  profile: "Profile",
  terms: "Terms",
};

export default function SignupPage() {
  return (
    <RedirectIfAuthed>
      <SignupForm />
    </RedirectIfAuthed>
  );
}

function SignupForm() {
  const { register } = useAuth();
  const router = useRouter();
  const [step, setStep] = useState<Step>("credentials");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [fullName, setFullName] = useState("");
  const [company, setCompany] = useState("");
  const [jobTitle, setJobTitle] = useState("");
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const stepIndex = STEPS.indexOf(step);

  const validateCredentials = () => {
    if (password.length < 8) {
      setError("Password must be at least 8 characters");
      return false;
    }
    if (password !== confirmPassword) {
      setError("Passwords do not match");
      return false;
    }
    return true;
  };

  const validateProfile = () => {
    if (!fullName.trim()) {
      setError("Full name is required");
      return false;
    }
    return true;
  };

  const goNext = () => {
    setError(null);
    if (step === "credentials" && !validateCredentials()) return;
    if (step === "profile" && !validateProfile()) return;
    if (step === "credentials") setStep("profile");
    else if (step === "profile") setStep("terms");
  };

  const goBack = () => {
    setError(null);
    if (step === "terms") setStep("profile");
    else if (step === "profile") setStep("credentials");
  };

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (step !== "terms") {
      goNext();
      return;
    }

    if (!termsAccepted) {
      setError("You must accept the terms to create an account");
      return;
    }

    setSubmitting(true);
    try {
      await register({
        email: email.trim(),
        password,
        full_name: fullName.trim(),
        company: company.trim() || undefined,
        job_title: jobTitle.trim() || undefined,
        terms_accepted: true,
        terms_version: authContent.termsVersion,
      });
      router.push("/app");
    } catch (err) {
      setError(formatApiError(err, "Registration failed"));
    } finally {
      setSubmitting(false);
    }
  };

  const subtitles: Record<Step, string> = {
    credentials: "Start with your email and a secure password.",
    profile: "Tell us a bit about yourself.",
    terms: "Review and accept the terms to finish.",
  };

  return (
    <AuthFormMotion from="left" className="w-full">
      <div className="text-center">
        <h1 className="font-display text-[2rem] font-semibold leading-tight tracking-[-0.03em] text-ink sm:text-[2.15rem]">
          Create account
        </h1>
        <p className="mt-2.5 text-[13.5px] leading-relaxed text-ink-muted">{subtitles[step]}</p>
      </div>

      <div className="mt-7 mb-6 flex items-center gap-2">
        {STEPS.map((s, i) => {
          const done = i < stepIndex;
          const active = i === stepIndex;
          return (
            <div key={s} className="flex flex-1 items-center gap-2">
              <div className="flex flex-1 flex-col items-center gap-1">
                <div
                  className={cn(
                    "flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-semibold transition-all",
                    done &&
                      "bg-emerald-50 text-emerald-600 ring-1 ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-400 dark:ring-emerald-500/30",
                    active && "bg-ink text-canvas shadow-sm",
                    !done && !active && "border border-line bg-canvas text-ink-faint",
                  )}
                >
                  {done ? <Check className="h-2.5 w-2.5" /> : i + 1}
                </div>
                <span
                  className={cn(
                    "text-[11px] font-medium",
                    active && "text-ink-soft",
                    done && "text-ink-muted",
                    !done && !active && "text-ink-faint",
                  )}
                >
                  {STEP_LABELS[s]}
                </span>
              </div>
              {i < STEPS.length - 1 && (
                <div
                  className={cn(
                    "mb-4 h-px w-6 shrink-0 rounded-full transition-colors",
                    done ? "bg-emerald-200 dark:bg-emerald-500/40" : "bg-line",
                  )}
                />
              )}
            </div>
          );
        })}
      </div>

      <form onSubmit={onSubmit} className="space-y-4">
        {step === "credentials" && (
          <>
            <Field label="Email" htmlFor="email">
              <input
                id="email"
                type="email"
                autoComplete="email"
                required
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className={fieldClassName()}
              />
            </Field>
            <Field label="Password" htmlFor="password">
              <div className="relative">
                <input
                  id="password"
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
            </Field>
            <Field label="Confirm password" htmlFor="confirmPassword">
              <input
                id="confirmPassword"
                type="password"
                autoComplete="new-password"
                required
                minLength={8}
                placeholder="Repeat your password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                className={fieldClassName()}
              />
            </Field>
          </>
        )}

        {step === "profile" && (
          <>
            <Field label="Full name" htmlFor="fullName">
              <input
                id="fullName"
                type="text"
                autoComplete="name"
                required
                placeholder="Jane Doe"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className={fieldClassName()}
              />
            </Field>
            <Field label="Company" htmlFor="company">
              <input
                id="company"
                type="text"
                autoComplete="organization"
                placeholder="Acme Inc (optional)"
                value={company}
                onChange={(e) => setCompany(e.target.value)}
                className={fieldClassName()}
              />
            </Field>
            <Field label="Job title" htmlFor="jobTitle">
              <input
                id="jobTitle"
                type="text"
                autoComplete="organization-title"
                placeholder="Engineering lead (optional)"
                value={jobTitle}
                onChange={(e) => setJobTitle(e.target.value)}
                className={fieldClassName()}
              />
            </Field>
          </>
        )}

        {step === "terms" && (
          <>
            <div className="max-h-52 overflow-y-auto rounded-xl border border-line bg-elevated p-4 scrollbar-thin">
              <p className="font-display text-sm font-semibold text-ink">{authContent.termsTitle}</p>
              <div className="mt-4 space-y-4">
                {authContent.termsSections.map((section) => (
                  <div key={section.title}>
                    <p className="text-xs font-medium text-ink-soft">{section.title}</p>
                    <p className="mt-1 text-xs leading-relaxed text-ink-muted">{section.body}</p>
                  </div>
                ))}
              </div>
            </div>
            <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-line bg-elevated p-4 transition hover:border-line-strong">
              <div
                className={cn(
                  "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-all",
                  termsAccepted ? "border-brand bg-brand/10" : "border-line-strong bg-transparent",
                )}
              >
                <input
                  type="checkbox"
                  checked={termsAccepted}
                  onChange={(e) => setTermsAccepted(e.target.checked)}
                  className="sr-only"
                />
                {termsAccepted && <Check className="h-2.5 w-2.5 text-brand" />}
              </div>
              <span className="text-sm leading-relaxed text-ink-soft">
                I have read and agree to the Kontxt.dev Terms of Service & Privacy Consent (v
                {authContent.termsVersion}).
              </span>
            </label>
          </>
        )}

        {error && (
          <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 dark:border-red-500/25 dark:bg-red-500/10">
            <p className="text-sm text-red-700 dark:text-red-300">{error}</p>
          </div>
        )}

        <div className="flex gap-3 pt-2">
          {step !== "credentials" && (
            <button
              type="button"
              onClick={goBack}
              className={cn(
                "flex h-12 flex-1 items-center justify-center rounded-xl border border-line bg-surface",
                "text-[14px] font-medium text-ink-soft transition hover:bg-elevated",
              )}
            >
              Back
            </button>
          )}
          <button
            type="submit"
            disabled={submitting}
            className={cn(
              "flex h-12 items-center justify-center rounded-xl bg-ink text-[14px] font-semibold text-canvas",
              "transition hover:opacity-90 active:scale-[0.99]",
              "disabled:pointer-events-none disabled:opacity-50",
              step !== "credentials" ? "flex-1" : "w-full",
            )}
          >
            {submitting ? (
              <span className="flex items-center gap-2">
                <span className="dot-indexing" />
                Creating…
              </span>
            ) : step === "terms" ? (
              "Create account"
            ) : (
              "Continue"
            )}
          </button>
        </div>
      </form>

      <p className="mt-8 text-center text-[13.5px] text-ink-muted">
        Already have an account?{" "}
        <Link href="/login" className="font-semibold text-ink hover:underline">
          Sign in
        </Link>
      </p>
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

function Field({
  label,
  htmlFor,
  children,
}: {
  label: string;
  htmlFor: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <label htmlFor={htmlFor} className="mb-2 block text-[13px] font-medium text-ink-soft">
        {label}
      </label>
      {children}
    </div>
  );
}
