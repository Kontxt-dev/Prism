import { cn } from "@/lib/utils";
import { type AccentTone, accentClasses } from "@/lib/gradients";

type CardVariant = "default" | "elevated" | "premium" | "ghost" | "gradient";

const variantClasses: Record<CardVariant, string> = {
  default: "border border-line bg-surface shadow-card",
  elevated: "border border-line bg-elevated shadow-card",
  premium:
    "border border-line bg-surface shadow-card hover:-translate-y-1 hover:shadow-card-hover hover:border-brand/30",
  ghost: "border border-dashed border-line-strong bg-elevated/40",
  gradient: "border border-transparent text-white bg-grad-navy shadow-btn",
};

export function Card({
  children,
  className,
  variant = "default",
  hover = false,
  padding = "md",
}: {
  children: React.ReactNode;
  className?: string;
  variant?: CardVariant;
  hover?: boolean;
  padding?: "none" | "sm" | "md" | "lg";
}) {
  const pad =
    padding === "none"
      ? ""
      : padding === "sm"
        ? "p-4"
        : padding === "lg"
          ? "p-7 sm:p-8"
          : "p-5 sm:p-6";

  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-[10px] transition-all duration-250 ease-premium",
        variantClasses[variant],
        hover && variant !== "premium" && "hover:-translate-y-1 hover:shadow-card-hover",
        pad,
        className,
      )}
    >
      {children}
    </div>
  );
}

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  accent = "brand",
  href,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  icon?: React.ElementType;
  accent?: AccentTone;
  href?: string;
}) {
  const tones = accentClasses[accent];
  const inner = (
    <>
      <div className={cn("pointer-events-none absolute -right-6 -top-8 h-24 w-24 rounded-full bg-gradient-to-br opacity-40 blur-2xl", tones.orb)} />
      <div className="relative flex items-start justify-between gap-3">
        <div>
          <p className="text-[12px] font-medium uppercase tracking-[0.08em] text-ink-faint">{label}</p>
          <p className="mt-2 font-display text-[28px] font-semibold tracking-[-0.03em] text-ink">{value}</p>
          {hint && <p className="mt-1.5 text-[13px] text-ink-muted">{hint}</p>}
        </div>
        {Icon && (
          <span className={cn("flex h-10 w-10 items-center justify-center rounded-lg ring-1 ring-inset", tones.soft, tones.text, tones.ring)}>
            <Icon className="h-4.5 w-4.5 h-[18px] w-[18px]" strokeWidth={1.75} />
          </span>
        )}
      </div>
    </>
  );

  if (href) {
    return (
      <a href={href} className="block">
        <Card variant="premium" className="h-full">
          {inner}
        </Card>
      </a>
    );
  }

  return (
    <Card variant="premium" className="h-full">
      {inner}
    </Card>
  );
}

export function FeatureCard({
  title,
  description,
  icon: Icon,
  accent = "brand",
  action,
  className,
}: {
  title: string;
  description?: string;
  icon?: React.ElementType;
  accent?: AccentTone;
  action?: React.ReactNode;
  className?: string;
}) {
  const tones = accentClasses[accent];
  return (
    <Card variant="premium" className={cn("flex h-full flex-col", className)}>
      <div className={cn("pointer-events-none absolute -right-8 -top-10 h-28 w-28 rounded-full bg-gradient-to-br opacity-30 blur-3xl", tones.orb)} />
      {Icon && (
        <span className={cn("relative mb-4 flex h-11 w-11 items-center justify-center rounded-[10px] ring-1 ring-inset", tones.soft, tones.text, tones.ring)}>
          <Icon className="h-5 w-5" strokeWidth={1.75} />
        </span>
      )}
      <h3 className="relative font-display text-[16px] font-semibold tracking-[-0.02em] text-ink">{title}</h3>
      {description && (
        <p className="relative mt-2 flex-1 text-[13.5px] leading-relaxed text-ink-muted">{description}</p>
      )}
      {action && <div className="relative mt-5">{action}</div>}
    </Card>
  );
}
