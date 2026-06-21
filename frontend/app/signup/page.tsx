"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { AuthShell, RedirectIfAuthed } from "@/components/auth/auth-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { authContent } from "@/config/site";
import { formatApiError } from "@/lib/api";

type Step = "credentials" | "profile" | "terms";

const STEPS: Step[] = ["credentials", "profile", "terms"];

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
    profile: "Tell us a bit about you so we can personalize your workspace.",
    terms: "Review and accept the terms to finish creating your account.",
  };

  return (
    <AuthShell
      title="Create your account"
      subtitle={subtitles[step]}
      footer={
        <>
          Already have an account?{" "}
          <Link href="/login" className="text-white/60 hover:text-white">
            Sign in
          </Link>
        </>
      }
    >
      <div className="mb-6 flex gap-2">
        {STEPS.map((s, i) => (
          <div
            key={s}
            className={`h-1 flex-1 rounded-full transition-colors ${
              i <= stepIndex ? "bg-prism-cyan/70" : "bg-white/10"
            }`}
          />
        ))}
      </div>

      <form onSubmit={onSubmit} className="space-y-4">
        {step === "credentials" && (
          <>
            <Field label="Email" htmlFor="email">
              <Input
                id="email"
                type="email"
                autoComplete="email"
                required
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </Field>
            <Field label="Password" htmlFor="password">
              <Input
                id="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={8}
                placeholder="At least 8 characters"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            <Field label="Confirm password" htmlFor="confirmPassword">
              <Input
                id="confirmPassword"
                type="password"
                autoComplete="new-password"
                required
                minLength={8}
                placeholder="Repeat your password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
              />
            </Field>
          </>
        )}

        {step === "profile" && (
          <>
            <Field label="Full name" htmlFor="fullName">
              <Input
                id="fullName"
                type="text"
                autoComplete="name"
                required
                placeholder="Jane Doe"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
              />
            </Field>
            <Field label="Company" htmlFor="company">
              <Input
                id="company"
                type="text"
                autoComplete="organization"
                placeholder="Acme Inc (optional)"
                value={company}
                onChange={(e) => setCompany(e.target.value)}
              />
            </Field>
            <Field label="Job title" htmlFor="jobTitle">
              <Input
                id="jobTitle"
                type="text"
                autoComplete="organization-title"
                placeholder="Engineering lead (optional)"
                value={jobTitle}
                onChange={(e) => setJobTitle(e.target.value)}
              />
            </Field>
          </>
        )}

        {step === "terms" && (
          <>
            <div className="max-h-56 overflow-y-auto rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
              <p className="font-display text-sm font-semibold text-white/90">{authContent.termsTitle}</p>
              <div className="mt-4 space-y-4">
                {authContent.termsSections.map((section) => (
                  <div key={section.title}>
                    <p className="text-xs font-medium text-white/70">{section.title}</p>
                    <p className="mt-1 text-xs leading-relaxed text-white/45">{section.body}</p>
                  </div>
                ))}
              </div>
            </div>
            <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
              <input
                type="checkbox"
                checked={termsAccepted}
                onChange={(e) => setTermsAccepted(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-white/20 bg-transparent accent-prism-cyan"
              />
              <span className="text-sm leading-relaxed text-white/60">
                I have read and agree to the Prism Terms of Service & Privacy Consent (v
                {authContent.termsVersion}).
              </span>
            </label>
          </>
        )}

        {error && (
          <p className="rounded-xl border border-red-400/20 bg-red-400/[0.06] px-4 py-3 text-sm text-red-200/90">
            {error}
          </p>
        )}

        <div className="flex gap-3 pt-2">
          {step !== "credentials" && (
            <Button
              type="button"
              onClick={goBack}
              className="h-11 flex-1 glass text-white/70 hover:text-white"
            >
              Back
            </Button>
          )}
          <Button
            type="submit"
            disabled={submitting}
            className="h-11 flex-1 bg-white text-void hover:bg-white/90 disabled:opacity-60"
          >
            {submitting
              ? "Creating account…"
              : step === "terms"
                ? "Create account"
                : "Continue"}
          </Button>
        </div>
      </form>
    </AuthShell>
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
      <label htmlFor={htmlFor} className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/35">
        {label}
      </label>
      {children}
    </div>
  );
}
