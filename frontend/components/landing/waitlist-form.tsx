"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowLeft, ArrowRight, CheckCircle2 } from "lucide-react";
import { siteConfig, waitlistContent } from "@/config/site";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { LogoMark } from "@/components/ui/logo";

export function WaitlistForm() {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [company, setCompany] = useState("");
  const [teamSize, setTeamSize] = useState<string>(waitlistContent.teamSizeOptions[0]);
  const [aiTool, setAiTool] = useState<string>(waitlistContent.aiToolOptions[0]);
  const [challenge, setChallenge] = useState("");
  const [website, setWebsite] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);

    try {
      const response = await fetch("/api/waitlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          email,
          company,
          teamSize,
          aiTool,
          challenge,
          website,
        }),
      });

      const data = (await response.json()) as { error?: string };

      if (!response.ok) {
        setError(data.error ?? "Something went wrong. Please try again.");
        return;
      }

      setSubmitted(true);
    } catch {
      setError(`Could not submit right now. Please email us at ${siteConfig.contactEmail}.`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden bg-void px-6 py-16">
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_70%_50%_at_50%_-10%,rgba(59,130,246,0.12),transparent_60%)]" />
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_50%_40%_at_80%_80%,rgba(96,165,250,0.06),transparent_50%)]" />
      <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-kontxt-blue/20 to-transparent" />

      <div className="relative w-full max-w-[480px]">
        <Link
          href="/"
          className="mb-6 inline-flex items-center gap-2 text-sm text-white/65 transition-colors hover:text-white/70"
        >
          <ArrowLeft size={15} />
          Back to home
        </Link>

        <div className="glass-strong rounded-3xl border border-white/[0.08] p-8 sm:p-10">
          {submitted ? (
            <div className="text-center">
              <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-kontxt-blue/10">
                <CheckCircle2 className="text-kontxt-lightBlue" size={28} />
              </div>
              <h1 className="heading-display mt-6 text-3xl">{waitlistContent.successTitle}</h1>
              <p className="body-lg mt-3 text-[15px]">{waitlistContent.successMessage}</p>
              <Link href="/" className="mt-8 inline-block">
                <Button className="bg-white text-void hover:bg-white/90">Back to home</Button>
              </Link>
            </div>
          ) : (
            <>
              <div className="mb-6 flex items-center gap-3">
                <LogoMark size="sm" />
                <span className="font-display text-[17px] font-bold text-white">{siteConfig.name}</span>
              </div>

              <span className="eyebrow">Early access</span>
              <h1 className="heading-display mt-3 text-3xl">{waitlistContent.title}</h1>
              <p className="mt-3 text-sm leading-relaxed text-white/65">{waitlistContent.subtitle}</p>

              <form onSubmit={handleSubmit} className="mt-8 space-y-4">
                <div>
                  <label htmlFor="wl-name" className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/60">
                    {waitlistContent.fields.name}
                  </label>
                  <Input
                    id="wl-name"
                    required
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="Jane Doe"
                    autoComplete="name"
                  />
                </div>

                <div>
                  <label htmlFor="wl-email" className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/60">
                    {waitlistContent.fields.email}
                  </label>
                  <Input
                    id="wl-email"
                    required
                    type="email"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                    placeholder="jane@company.com"
                    autoComplete="email"
                  />
                </div>

                <div>
                  <label htmlFor="wl-company" className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/60">
                    {waitlistContent.fields.company}
                  </label>
                  <Input
                    id="wl-company"
                    value={company}
                    onChange={(event) => setCompany(event.target.value)}
                    placeholder="Acme Inc."
                    autoComplete="organization"
                  />
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div>
                    <label htmlFor="wl-team" className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/60">
                      {waitlistContent.fields.teamSize}
                    </label>
                    <Select id="wl-team" value={teamSize} onChange={(event) => setTeamSize(event.target.value)}>
                      {waitlistContent.teamSizeOptions.map((option) => (
                        <option key={option} value={option} className="bg-void text-white">
                          {option}
                        </option>
                      ))}
                    </Select>
                  </div>

                  <div>
                    <label htmlFor="wl-tool" className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/60">
                      {waitlistContent.fields.aiTool}
                    </label>
                    <Select id="wl-tool" value={aiTool} onChange={(event) => setAiTool(event.target.value)}>
                      {waitlistContent.aiToolOptions.map((option) => (
                        <option key={option} value={option} className="bg-void text-white">
                          {option}
                        </option>
                      ))}
                    </Select>
                  </div>
                </div>

                <div>
                  <label htmlFor="wl-challenge" className="mb-2 block font-mono text-[10px] uppercase tracking-wider text-white/60">
                    {waitlistContent.fields.challenge}
                  </label>
                  <Textarea
                    id="wl-challenge"
                    value={challenge}
                    onChange={(event) => setChallenge(event.target.value)}
                    placeholder="e.g. Too much time jumping between Sentry, Jira, and Cursor"
                    rows={3}
                    className="min-h-[96px]"
                  />
                </div>

                <input
                  type="text"
                  name="website"
                  value={website}
                  onChange={(event) => setWebsite(event.target.value)}
                  className="hidden"
                  tabIndex={-1}
                  autoComplete="off"
                  aria-hidden="true"
                />

                {error && (
                  <p className="rounded-xl border border-red-400/20 bg-red-400/10 px-4 py-3 text-sm text-red-200/90">
                    {error}
                  </p>
                )}

                <Button
                  type="submit"
                  disabled={submitting}
                  className="group mt-2 h-12 w-full bg-white text-void hover:bg-white/90"
                >
                  {submitting ? "Submittingâ€¦" : waitlistContent.submit}
                  {!submitting && (
                    <ArrowRight size={16} className="transition-transform group-hover:translate-x-0.5" />
                  )}
                </Button>

                <p className="text-center text-xs leading-relaxed text-white/55">
                  {waitlistContent.privacyNote}
                </p>
              </form>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
