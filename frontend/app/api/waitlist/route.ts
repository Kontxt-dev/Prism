import { siteConfig } from "@/config/site";
import { NextResponse } from "next/server";

type WaitlistPayload = {
  name: string;
  email: string;
  company?: string;
  teamSize: string;
  aiTool: string;
  challenge?: string;
  website?: string;
};

function isValidEmail(email: string) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email);
}

function buildLines(payload: WaitlistPayload) {
  return [
    `Name: ${payload.name}`,
    `Email: ${payload.email}`,
    `Company: ${payload.company || "—"}`,
    `Team size: ${payload.teamSize}`,
    `AI tool: ${payload.aiTool}`,
    `Challenge: ${payload.challenge || "—"}`,
  ];
}

async function notifyViaResend(payload: WaitlistPayload, to: string) {
  const apiKey = process.env.RESEND_API_KEY;
  if (!apiKey) return false;

  const from = process.env.WAITLIST_FROM_EMAIL ?? "Kontxt Waitlist <onboarding@resend.dev>";

  const response = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      from,
      to: [to],
      reply_to: payload.email,
      subject: `New Kontxt waitlist signup — ${payload.name}`,
      text: ["New waitlist signup", "", ...buildLines(payload)].join("\n"),
    }),
  });

  if (!response.ok) {
    throw new Error("Resend delivery failed");
  }

  return true;
}

async function notifyViaFormSubmit(payload: WaitlistPayload, to: string, origin: string) {
  const response = await fetch(`https://formsubmit.co/ajax/${encodeURIComponent(to)}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      // FormSubmit rejects requests without browser-like origin headers.
      Origin: origin,
      Referer: `${origin}/waitlist`,
    },
    body: JSON.stringify({
      _subject: `New Kontxt waitlist signup — ${payload.name}`,
      _template: "table",
      name: payload.name,
      email: payload.email,
      company: payload.company || "—",
      team_size: payload.teamSize,
      ai_tool: payload.aiTool,
      challenge: payload.challenge || "—",
    }),
  });

  const data = (await response.json().catch(() => null)) as { success?: string; message?: string } | null;

  // FormSubmit returns HTTP 200 even on failure, so check the success flag.
  if (!response.ok || !data || String(data.success) !== "true") {
    throw new Error(`FormSubmit delivery failed: ${data?.message ?? "unknown error"}`);
  }
}

export async function POST(request: Request) {
  let body: WaitlistPayload;

  try {
    body = (await request.json()) as WaitlistPayload;
  } catch {
    return NextResponse.json({ error: "Invalid request body." }, { status: 400 });
  }

  // Honeypot: silently accept bot submissions without notifying.
  if (body.website) {
    return NextResponse.json({ ok: true });
  }

  const name = body.name?.trim();
  const email = body.email?.trim().toLowerCase();
  const teamSize = body.teamSize?.trim();
  const aiTool = body.aiTool?.trim();

  if (!name || !email || !teamSize || !aiTool) {
    return NextResponse.json({ error: "Please fill in all required fields." }, { status: 400 });
  }

  if (!isValidEmail(email)) {
    return NextResponse.json({ error: "Please enter a valid email address." }, { status: 400 });
  }

  const payload: WaitlistPayload = {
    name,
    email,
    company: body.company?.trim() || undefined,
    teamSize,
    aiTool,
    challenge: body.challenge?.trim() || undefined,
  };

  const notifyEmail = process.env.WAITLIST_NOTIFY_EMAIL ?? siteConfig.contactEmail;
  const origin = request.headers.get("origin") ?? new URL(request.url).origin;

  try {
    const sentViaResend = await notifyViaResend(payload, notifyEmail);
    if (!sentViaResend) {
      await notifyViaFormSubmit(payload, notifyEmail, origin);
    }
    return NextResponse.json({ ok: true });
  } catch (error) {
    console.error("Waitlist delivery failed:", error);
    return NextResponse.json(
      { error: `Could not submit right now. Please email us at ${siteConfig.contactEmail}.` },
      { status: 503 },
    );
  }
}
