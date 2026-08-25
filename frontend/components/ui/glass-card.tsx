import { cn } from "@/lib/utils";
import { type AccentTone, accentClasses } from "@/lib/gradients";

export function GlassCard({
  children,
  className,
  accent = "brand",
}: {
  children: React.ReactNode;
  className?: string;
  accent?: AccentTone | "cyan" | "violet" | "magenta" | "blue";
}) {
  const mapped: AccentTone =
    accent === "cyan"
      ? "cyan"
      : accent === "violet" || accent === "magenta"
        ? "purple"
        : accent === "blue"
          ? "brand"
          : (accent as AccentTone);

  const tones = accentClasses[mapped];

  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-xl border border-line bg-surface p-6 shadow-card",
        "transition-colors hover:border-line-strong",
        className,
      )}
    >
      <div className={cn("mb-4 h-1 w-8 rounded-full", tones.soft)} />
      {children}
    </div>
  );
}
