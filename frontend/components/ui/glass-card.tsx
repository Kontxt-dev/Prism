import { cn } from "@/lib/utils";

const accentMap = {
  cyan: "hover:border-kontxt-blue/20 hover:shadow-[0_0_40px_rgba(59,130,246,0.08)]",
  violet: "hover:border-prism-violet/20 hover:shadow-[0_0_40px_rgba(167,139,250,0.08)]",
  magenta: "hover:border-prism-magenta/20 hover:shadow-[0_0_40px_rgba(244,114,182,0.08)]",
  blue: "hover:border-kontxt-lightBlue/20 hover:shadow-[0_0_40px_rgba(96,165,250,0.08)]",
};

const dotMap = {
  cyan: "bg-kontxt-blue",
  violet: "bg-prism-violet",
  magenta: "bg-prism-magenta",
  blue: "bg-kontxt-lightBlue",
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
    <div className={cn("glass-card relative overflow-hidden p-6", accentMap[accent], className)}>
      <div
        className={cn(
          "pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent to-transparent opacity-60",
          accent === "cyan" && "via-kontxt-blue/40",
          accent === "violet" && "via-prism-violet/40",
          accent === "magenta" && "via-prism-magenta/40",
          accent === "blue" && "via-kontxt-lightBlue/40",
        )}
      />
      <div className={cn("mb-4 h-1 w-8 rounded-full opacity-60", dotMap[accent])} />
      {children}
    </div>
  );
}
