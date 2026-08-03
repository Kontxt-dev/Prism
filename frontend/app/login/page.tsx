"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import { AuthThemeButton, RedirectIfAuthed } from "@/components/auth/auth-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { LogoMark } from "@/components/ui/logo";
import { formatApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

const Aurora = dynamic(() => import("@/components/ui/aurora"), { ssr: false });

const AURORA_STOPS: [string, string, string] = ["#A8B8D8", "#2B4484", "#1B2A4B"];

export default function LoginPage() {
  return (
    <RedirectIfAuthed>
      <LoginForm />
    </RedirectIfAuthed>
  );
}

function LoginForm() {
  const { login } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(email, password);
      router.push("/app");
    } catch (err) {
      setError(formatApiError(err, "Invalid email or password"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-[#060D17] px-4 py-8 sm:px-6 sm:py-10">
      {/* Full-page Aurora background */}
      <div className="pointer-events-none absolute inset-0 z-0">
        <Aurora colorStops={AURORA_STOPS} blend={0.5} amplitude={1.0} speed={0.5} />
      </div>

      <AuthThemeButton />

      <div className="relative z-10 grid w-full max-w-[1040px] overflow-hidden rounded-[28px] border border-line bg-transparent shadow-panel lg:grid-cols-2 lg:rounded-[40px]">
        {/* Left — rounded cutout; surface fills the frame around it */}
        <aside className="relative hidden min-h-[560px] overflow-hidden p-3 lg:block">
          <div className="relative h-full rounded-[24px] shadow-[0_0_0_100vmax_rgb(var(--surface))] lg:rounded-[28px]">
            <div className="relative z-10 flex h-full flex-col justify-between p-9 xl:p-11">
              <div className="flex items-center gap-3">
                <LogoMark size="sm" />
                <span className="text-[17px] font-semibold tracking-[-0.03em] text-white">
                  Kontxt<span className="text-[#8BA3D4]">.dev</span>
                </span>
              </div>

              <div className="max-w-[340px] pb-2">
                <h2 className="font-display text-[2.35rem] font-semibold leading-[1.15] tracking-[-0.03em] text-white xl:text-[2.65rem]">
                Nothing starts
                from zero
                </h2>
                <p className="mt-4 text-[14px] leading-relaxed text-white/75">
                Bring your entire engineering stack together into a single source of truth, without the hassle of managing multiple tools.
                </p>
              </div>
            </div>
          </div>
        </aside>

        {/* Right — form */}
        <section className="flex flex-col justify-center bg-surface px-7 py-10 sm:px-12 sm:py-14 lg:px-14 xl:px-16">
          <div className="mx-auto w-full max-w-[380px]">
            <div className="text-center">
              <h1 className="font-display text-[2rem] font-semibold leading-tight tracking-[-0.03em] text-ink sm:text-[2.15rem]">
                Welcome Back
              </h1>
              <p className="mt-2.5 text-[13.5px] leading-relaxed text-ink-muted">
              Sign in to your Kontxt.dev account to continue
              </p>
            </div>

            <form onSubmit={onSubmit} className="mt-9 space-y-5">
              <div>
                <label htmlFor="email" className="mb-2 block text-[13px] font-medium text-ink-soft">
                  Email
                </label>
                <input
                  id="email"
                  type="email"
                  autoComplete="email"
                  required
                  placeholder="Enter your email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className={cn(
                    "h-12 w-full rounded-xl border-0 bg-elevated px-4 text-[14px] text-ink",
                    "placeholder:text-ink-faint outline-none transition",
                    "focus:ring-2 focus:ring-ink/10",
                  )}
                />
              </div>

              <div>
                <label
                  htmlFor="password"
                  className="mb-2 block text-[13px] font-medium text-ink-soft"
                >
                  Password
                </label>
                <div className="relative">
                  <input
                    id="password"
                    type={showPw ? "text" : "password"}
                    autoComplete="current-password"
                    required
                    placeholder="Enter your password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className={cn(
                      "h-12 w-full rounded-xl border-0 bg-elevated px-4 pr-11 text-[14px] text-ink",
                      "placeholder:text-ink-faint outline-none transition",
                      "focus:ring-2 focus:ring-ink/10",
                    )}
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

              <div className="flex items-center justify-between gap-3 pt-0.5">
                <label className="flex cursor-pointer items-center gap-2.5 select-none">
                  <input
                    type="checkbox"
                    checked={remember}
                    onChange={(e) => setRemember(e.target.checked)}
                    className="h-4 w-4 rounded border-line-strong text-ink accent-ink"
                  />
                  <span className="text-[13px] text-ink-soft">Remember me</span>
                </label>
                <span className="text-[13px] font-medium text-ink">Forgot Password</span>
              </div>

              {error && (
                <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 dark:border-red-500/25 dark:bg-red-500/10">
                  <p className="text-sm text-red-700 dark:text-red-300">{error}</p>
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className={cn(
                  "mt-1 flex h-12 w-full items-center justify-center rounded-xl bg-ink text-[14px] font-semibold text-canvas",
                  "transition hover:opacity-90 active:scale-[0.99]",
                  "disabled:pointer-events-none disabled:opacity-50",
                )}
              >
                {submitting ? (
                  <span className="flex items-center gap-2">
                    <span className="dot-indexing" />
                    Signing in…
                  </span>
                ) : (
                  "Sign In"
                )}
              </button>

              <div className="relative py-1">
                <div className="absolute inset-0 flex items-center">
                  <div className="w-full border-t border-line" />
                </div>
                <div className="relative flex justify-center text-[12px]">
                  <span className="bg-surface px-3 text-ink-faint">Or</span>
                </div>
              </div>

              <button
                type="button"
                disabled
                title="Google sign-in coming soon"
                className={cn(
                  "flex h-12 w-full items-center justify-center gap-2.5 rounded-xl border border-line bg-surface",
                  "text-[14px] font-medium text-ink-soft opacity-70",
                )}
              >
                <GoogleGlyph />
                Sign In with Google
              </button>
            </form>

            <p className="mt-8 text-center text-[13.5px] text-ink-muted">
              Don&apos;t have an account?{" "}
              <Link href="/signup" className="font-semibold text-ink hover:underline">
                Sign Up
              </Link>
            </p>
          </div>
        </section>
      </div>
    </div>
  );
}

function GoogleGlyph() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path
        fill="#4285F4"
        d="M17.64 9.2c0-.637-.057-1.251-.164-1.84H9v3.481h4.844a4.14 4.14 0 0 1-1.796 2.716v2.259h2.908c1.702-1.567 2.684-3.875 2.684-6.615Z"
      />
      <path
        fill="#34A853"
        d="M9 18c2.43 0 4.467-.806 5.956-2.18l-2.908-2.259c-.806.54-1.837.86-3.048.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332A8.997 8.997 0 0 0 9 18Z"
      />
      <path
        fill="#FBBC05"
        d="M3.964 10.71A5.41 5.41 0 0 1 3.682 9c0-.593.102-1.17.282-1.71V4.958H.957A8.997 8.997 0 0 0 0 9c0 1.452.348 2.827.957 4.042l3.007-2.332Z"
      />
      <path
        fill="#EA4335"
        d="M9 3.58c1.321 0 2.508.454 3.44 1.345l2.582-2.58C13.463.891 11.426 0 9 0A8.997 8.997 0 0 0 .957 4.958L3.964 7.29C4.672 5.163 6.656 3.58 9 3.58Z"
      />
    </svg>
  );
}
