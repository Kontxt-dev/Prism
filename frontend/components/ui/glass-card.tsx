import { cn } from "@/lib/utils";

const accentMap = {
  cyan: "hover:border-brand/20 hover:shadow-sm",
  violet: "hover:border-indigo-200 hover:shadow-sm",
  magenta: "hover:border-pink-200 hover:shadow-sm",
  blue: "hover:border-blue-200 hover:shadow-sm",
};

const dotMap = {
  cyan: "bg-brand",
  violet: "bg-indigo-500",
  magenta: "bg-pink-500",
  blue: "bg-blue-500",
};

export function GlassCard({
  children,
  className,
  accent = "cyan",
}: {
  children: React.ReactNode;
  className?: string;
  accent?: keyof typeof accentMap;
}) {
  return (
    <div className={cn("rounded-xl border border-line bg-surface p-6 shadow-card", accentMap[accent], className)}>
      <div
        className={cn(
          "pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent to-transparent opacity-40",
          accent === "cyan" && "via-brand/60",
          accent === "violet" && "via-indigo-400/60",
          accent === "magenta" && "via-pink-400/60",
          accent === "blue" && "via-blue-400/60",
        )}
      />
      <div className={cn("mb-4 h-1 w-8 rounded-full opacity-60", dotMap[accent])} />
      {children}
    </div>
  );
}
