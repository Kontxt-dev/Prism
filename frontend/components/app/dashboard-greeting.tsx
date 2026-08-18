"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/utils";

type DayPart = "late" | "morning" | "afternoon" | "evening" | "night";

type Greeting = {
  /** Spoken like a chat turn to the user */
  say: string;
  /** Softer follow-up — empathy / psychology beat */
  aside: string;
};

function dayPartFromHour(hour: number): DayPart {
  if (hour < 5) return "late";
  if (hour < 12) return "morning";
  if (hour < 17) return "afternoon";
  if (hour < 21) return "evening";
  return "night";
}

function dayPartLabel(part: DayPart): string {
  switch (part) {
    case "late":
      return "Late-night honesty hour";
    case "morning":
      return "Morning soft launch";
    case "afternoon":
      return "Afternoon real-talk";
    case "evening":
      return "Evening decompress";
    case "night":
      return "Night-owl check-in";
  }
}

/**
 * Large pools per day-part — conversational, sarcastic, psych-aware.
 * Name is only in the Hey header; lines speak TO the user.
 */
const POOL: Record<DayPart, Greeting[]> = {
  late: [
    {
      say: "Okay… it's past the hour where good decisions go to die.",
      aside: "Your brain wants heroics. Your body wants a blanket. Pick the blanket after one last grounded question.",
    },
    {
      say: "Sleep debt just CC'd me on this session.",
      aside: "You're not failing — you're running on empty. Ship small, then shut the laptop like a responsible legend.",
    },
    {
      say: "3am courage is real. 3am judgment… negotiable.",
      aside: "If this is anxiety coding, breathe once. If it's flow, ride it — then stop before you invent a new framework.",
    },
    {
      say: "The world is quiet. Your tabs are not.",
      aside: "Quiet hours trick us into overworking. One clear ask in Chat, then lights out.",
    },
    {
      say: "Production isn't judging you. Your future self might.",
      aside: "Be kind to tomorrow-you. Leave a note, not a landmine.",
    },
    {
      say: "Coffee at this hour is a plot twist, not a strategy.",
      aside: "Hydrate, ask Kontxt the hard question, then exit like you meant to all along.",
    },
    {
      say: "You're here because something won't leave your head.",
      aside: "Externalize it. Dump the bug into Chat — brains hate unfinished loops more than late nights.",
    },
    {
      say: "Night owls aren't broken. They're just badly scheduled.",
      aside: "Own the chronotype, not the guilt. Finish one thread, then rest without the TED Talk.",
    },
  ],
  morning: [
    {
      say: "Fresh buffer. Same backlog. Different you (allegedly).",
      aside: "Mornings reward tiny wins. Index something, ask one sharp question — momentum loves easy starts.",
    },
    {
      say: "The backlog practiced passive-aggression overnight.",
      aside: "Don't negotiate with it yet. Warm up with context, not heroics. Your cortisol will thank you.",
    },
    {
      say: "Coffee first. Identity crisis second. Code third.",
      aside: "You're allowed to arrive slowly. Clarity shows up after caffeine, not before.",
    },
    {
      say: "Rise and compile — or at least pretend convincingly.",
      aside: "Imposter feelings peak before noon. They're lying. Your indexed repo is receipts.",
    },
    {
      say: "Sun's up. Flaky tests are not. Classic.",
      aside: "Start with something you can finish in 20 minutes. Brains love closed loops before Slack opens.",
    },
    {
      say: "Morning you is optimistic. Afternoon you will audit that.",
      aside: "Use the optimism. Ask Chat the question you've been avoiding — mornings are for brave, not busy.",
    },
    {
      say: "Hydrate like your uptime depends on it. It does.",
      aside: "Low water = high drama. Drink, then open a grounded prompt instead of doomscrolling the board.",
    },
    {
      say: "You showed up. That's already more than the snooze button.",
      aside: "Self-trust is built in boring reps. One solid Chat turn > three frantic tabs.",
    },
    {
      say: "Inbox zero is a myth. Context zero is optional.",
      aside: "Protect the first hour. Let Kontxt hold the codebase while you hold your attention.",
    },
    {
      say: "Good morning to everyone except that semi-broken auth flow.",
      aside: "Name the dragon early. Ambiguity thrives in silence — citations don't.",
    },
  ],
  afternoon: [
    {
      say: "Post-lunch latency has entered the chat.",
      aside: "Your focus dipped on purpose — biology, not weakness. Switch to smaller asks; save deep work for the next spike.",
    },
    {
      say: "Peak 'just one more refactor' hours. Dangerous.",
      aside: "Scope creep loves sleepy brains. Define done before you touch the diff.",
    },
    {
      say: "The afternoon slump called. It wants your tab count.",
      aside: "Close three. Keep one. Ask Kontxt instead of opening a fourth Stack Overflow rabbit hole.",
    },
    {
      say: "Meetings ate the morning. You still get an afternoon.",
      aside: "Protect a 25-minute block like it's production. Chat is faster than another sync that could've been async.",
    },
    {
      say: "Halfway through the day. Patience at roughly 47%.",
      aside: "That's normal. Lower the bar for progress, raise the bar for clarity. Grounded answers help both.",
    },
    {
      say: "Snack? Stretch? Existential dread? Pick two.",
      aside: "Bodies keep the score. Move once, then come back meaner (and nicer) to the bug.",
    },
    {
      say: "Your brain wants dopamine. The board wants closure.",
      aside: "Compromise: one citation-backed answer, one tiny merge. Fake productivity can wait.",
    },
    {
      say: "If everything feels urgent, nothing is.",
      aside: "Afternoon anxiety loves fake fires. Triage with Kontxt — what's actually in the code?",
    },
    {
      say: "Yes, you can still salvage this day.",
      aside: "Salvage ≠ sprint. One honest question beats three heroic half-starts.",
    },
    {
      say: "The ticket says 'easy'. The ticket is lying.",
      aside: "Believe the codebase. Ask for the path with evidence — your gut is tired by now.",
    },
  ],
  evening: [
    {
      say: "Golden hour for 'quick' bugs. Narrator: they weren't.",
      aside: "Evenings are for closing loops, not opening sagas. Aim for one clean resolution.",
    },
    {
      say: "Dinner can wait — but your blood sugar cannot.",
      aside: "Eat something. Hangry debugging invents bugs that weren't invited.",
    },
    {
      say: "Standup is over. The quiet part of the day finally began.",
      aside: "Use the quiet. Deep focus returns when Slack goes soft. Kontxt's ready when you are.",
    },
    {
      say: "You're not behind. You're just online.",
      aside: "Comparison is a productivity tax. Ship your thread, not someone else's highlight reel.",
    },
    {
      say: "Evening brain wants tidy endings.",
      aside: "Give it one: a answered question, a noted TODO, a closed tab. Ritual > rumination.",
    },
    {
      say: "The day tried it. You're still here.",
      aside: "That's resilience, not failure. Ask something sharp, then leave some mystery for tomorrow.",
    },
    {
      say: "Slack is quieter. Your thoughts are louder.",
      aside: "Write them into Chat. External memory is how engineers stop carrying the whole repo in their skull.",
    },
    {
      say: "If you're rewriting the architecture at 7pm… we should talk.",
      aside: "Talk to Kontxt first. Big redesigns need daylight and witnesses.",
    },
    {
      say: "Wind-down mode: fewer tabs, better questions.",
      aside: "Your nervous system notices when you stop thrashing. Be the adult in the terminal.",
    },
  ],
  night: [
    {
      say: "Night mode on. Productivity cosplay loading…",
      aside: "It's okay if tonight is maintenance, not mastery. Consistency beats midnight epiphanies.",
    },
    {
      say: "The bugs come out after dark. Unrelated: so did you.",
      aside: "Curiosity is fine. Obsession needs a bedtime. One grounded answer, then log off with dignity.",
    },
    {
      say: "Late enough that every idea sounds genius.",
      aside: "We'll fact-check with the repo. Future-you prefers citations over vibes.",
    },
    {
      say: "You're not lazy for being tired. You're biological.",
      aside: "Respect the hardware. Ask Kontxt the question that unblocks tomorrow — then power down.",
    },
    {
      say: "Dark UI, darker humor, soft landing.",
      aside: "If anxiety dragged you here, name it. If inspiration did — capture it, don't chase it all night.",
    },
    {
      say: "The perfect commit message can wait until morning.",
      aside: "Draft ugly. Sleep. Edit sober. That's senior energy.",
    },
    {
      say: "Scrolling feels like work. It isn't.",
      aside: "Replace the scroll with one precise Chat ask. Then celebrate by closing the laptop.",
    },
    {
      say: "Night owls aren't broken schedules — they're honest ones.",
      aside: "Own your window. Just don't let 'one more thing' become sunrise.",
    },
  ],
};

const AUTO_MS = 14000;
const VISIT_KEY = "kontxt_dash_greet_visit";

function shuffleIds(n: number, seed: number): number[] {
  const arr = Array.from({ length: n }, (_, i) => i);
  let s = seed >>> 0 || 1;
  for (let i = n - 1; i > 0; i--) {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    const j = s % (i + 1);
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

function fillHour(text: string, hour: number) {
  return text.replaceAll("{hour}", `${hour}:00-ish`);
}

function HiWave({ className }: { className?: string }) {
  return (
    <span className={cn("hi-wave-wrap inline-flex", className)} aria-hidden>
      <svg
        viewBox="0 0 64 64"
        className="hi-wave h-10 w-10 sm:h-12 sm:w-12"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <circle cx="32" cy="32" r="30" className="fill-[rgb(var(--brand)/0.12)]" />
        <path
          d="M28 38c2 6 8 9 14 7 4-1 7-5 7-9V22.5a3.5 3.5 0 0 0-7 0V30"
          className="stroke-[rgb(var(--brand))]"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M42 24.5a3.5 3.5 0 0 0-7 0V32M35 23.5a3.5 3.5 0 0 0-7 0V33M28 25.5a3.5 3.5 0 0 0-7 0V36c0 7 5 12 12 12h2"
          className="stroke-[rgb(var(--brand))]"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M46 18c2-3 6-4 8-3M48 14c1.5-2.5 5-3.5 7-2"
          className="stroke-[rgb(var(--brand-mid))]"
          strokeWidth="2"
          strokeLinecap="round"
          opacity="0.85"
        />
      </svg>
    </span>
  );
}

export function DashboardGreeting({
  firstName,
  className,
}: {
  firstName?: string | null;
  className?: string;
}) {
  const [part, setPart] = useState<DayPart>("morning");
  const [hour, setHour] = useState(9);
  const [deck, setDeck] = useState<number[]>([]);
  const [cursor, setCursor] = useState(0);
  const [entered, setEntered] = useState(false);
  const hoverPause = useRef(false);

  const rebuildDeck = useCallback((dayPart: DayPart, seed: number) => {
    const n = POOL[dayPart].length;
    setDeck(shuffleIds(n, seed));
    setCursor(0);
  }, []);

  useEffect(() => {
    const now = new Date();
    const h = now.getHours();
    const dp = dayPartFromHour(h);
    setHour(h);
    setPart(dp);

    let visit = 0;
    try {
      visit = Number(sessionStorage.getItem(VISIT_KEY) || "0") + 1;
      sessionStorage.setItem(VISIT_KEY, String(visit));
    } catch {
      visit = now.getMinutes() + 1;
    }
    rebuildDeck(dp, now.getTime() ^ (visit * 9973) ^ (h * 131));

    const t = window.requestAnimationFrame(() => setEntered(true));
    return () => window.cancelAnimationFrame(t);
  }, [rebuildDeck]);

  const pool = POOL[part];
  const activeId = deck[cursor] ?? 0;
  const greeting = pool[activeId] ?? pool[0];

  const say = useMemo(() => fillHour(greeting.say, hour), [greeting.say, hour]);
  const aside = useMemo(() => fillHour(greeting.aside, hour), [greeting.aside, hour]);

  const advance = useCallback(() => {
    setCursor((c) => {
      const next = c + 1;
      if (next >= deck.length) {
        // Reshuffle full bag — avoid immediate repeat of last line
        const last = deck[deck.length - 1] ?? 0;
        let seed = Date.now();
        let nextDeck = shuffleIds(pool.length, seed);
        let guard = 0;
        while (nextDeck[0] === last && pool.length > 1 && guard < 8) {
          seed += 17;
          nextDeck = shuffleIds(pool.length, seed);
          guard += 1;
        }
        setDeck(nextDeck);
        return 0;
      }
      return next;
    });
  }, [deck, pool.length]);

  // Auto-rotate — pause while hovering / focused
  useEffect(() => {
    if (deck.length === 0) return;
    const id = window.setInterval(() => {
      if (hoverPause.current) return;
      advance();
    }, AUTO_MS);
    return () => window.clearInterval(id);
  }, [advance, deck.length, part]);

  const displayName = firstName?.trim() || "there";

  return (
    <section
      className={cn(
        "hero-atmosphere relative mb-8 overflow-hidden rounded-xl border border-line bg-surface shadow-card light-edge",
        className,
      )}
      onMouseEnter={() => {
        hoverPause.current = true;
      }}
      onMouseLeave={() => {
        hoverPause.current = false;
      }}
      onFocusCapture={() => {
        hoverPause.current = true;
      }}
      onBlurCapture={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) {
          hoverPause.current = false;
        }
      }}
    >
      <div className="relative px-6 py-9 sm:px-10 sm:py-11">
        <div
          className={cn(
            "flex flex-wrap items-center gap-3 sm:gap-4",
            entered ? "hi-enter" : "opacity-0",
          )}
        >
          <HiWave />
          <div className="min-w-0">
            <p className="text-[13px] font-medium text-ink-faint">{dayPartLabel(part)}</p>
            <h1 className="mt-0.5 text-[clamp(1.85rem,4vw,2.65rem)] font-semibold leading-[1.05] tracking-[-0.04em] text-ink">
              Hey{" "}
              <span className="hi-name relative inline-block text-brand">
                {displayName}
                <span className="hi-name-underline" aria-hidden />
              </span>
            </h1>
          </div>
        </div>

        <button
          type="button"
          onClick={advance}
          key={`${part}-${activeId}`}
          className="greet-line mt-5 block max-w-2xl w-full text-left outline-none focus-visible:shadow-focus rounded-lg"
          aria-label="Next greeting"
        >
          <p className="text-[clamp(1.1rem,2.4vw,1.4rem)] font-semibold leading-snug tracking-[-0.02em] text-ink">
            {say}
          </p>
          <p className="mt-2 text-[14px] leading-relaxed text-ink-muted">
            {aside}
          </p>
        </button>
      </div>
    </section>
  );
}
