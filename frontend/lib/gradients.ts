/** Premium gradient utilities for Kontxt UI */

export const gradients = {
  brand: "var(--grad-brand)",
  brandHover: "var(--grad-brand-hover)",
  navy: "var(--grad-navy)",
  sky: "var(--grad-sky)",
  mint: "var(--grad-mint)",
  warm: "var(--grad-warm)",
  white: "var(--grad-white)",
  glow: "var(--bg-glow)",
  mesh: "var(--bg-mesh)",
} as const;

export type AccentTone = "brand" | "emerald" | "cyan" | "amber" | "rose" | "purple";

export const accentClasses: Record<
  AccentTone,
  { soft: string; text: string; ring: string; orb: string; pill: string }
> = {
  brand: {
    soft: "bg-brand-soft",
    text: "text-brand",
    ring: "ring-brand/20",
    orb: "from-brand/30 to-brand-mid/10",
    pill: "bg-brand-soft text-brand ring-1 ring-inset ring-brand/20",
  },
  emerald: {
    soft: "bg-emerald-500/10",
    text: "text-emerald-600 dark:text-emerald-300",
    ring: "ring-emerald-500/20",
    orb: "from-emerald-400/30 to-emerald-500/10",
    pill: "bg-emerald-500/10 text-emerald-700 ring-1 ring-inset ring-emerald-500/20 dark:text-emerald-300",
  },
  cyan: {
    soft: "bg-accent-cyan-soft",
    text: "text-accent-cyan",
    ring: "ring-accent-cyan/20",
    orb: "from-cyan-400/30 to-cyan-500/10",
    pill: "bg-accent-cyan-soft text-accent-cyan ring-1 ring-inset ring-accent-cyan/25",
  },
  amber: {
    soft: "bg-accent-amber-soft",
    text: "text-amber-700 dark:text-accent-amber",
    ring: "ring-amber-500/20",
    orb: "from-amber-400/30 to-amber-500/10",
    pill: "bg-accent-amber-soft text-amber-800 ring-1 ring-inset ring-amber-500/20 dark:text-accent-amber",
  },
  rose: {
    soft: "bg-accent-rose-soft",
    text: "text-rose-600 dark:text-accent-rose",
    ring: "ring-rose-500/20",
    orb: "from-rose-400/30 to-rose-500/10",
    pill: "bg-accent-rose-soft text-rose-700 ring-1 ring-inset ring-rose-500/20 dark:text-accent-rose",
  },
  purple: {
    soft: "bg-accent-purple-soft",
    text: "text-purple-700 dark:text-accent-purple",
    ring: "ring-purple-500/20",
    orb: "from-purple-400/30 to-purple-500/10",
    pill: "bg-accent-purple-soft text-purple-700 ring-1 ring-inset ring-purple-500/20 dark:text-accent-purple",
  },
};

export function gradientTextClass() {
  return "bg-clip-text text-transparent bg-grad-brand";
}
