import { cn } from "@/lib/utils";
import { forwardRef, type ButtonHTMLAttributes } from "react";

type Variant = "default" | "primary" | "cyan" | "danger" | "ghost" | "subtle";
type Size = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

const variantClasses: Record<Variant, string> = {
  default:
    "border border-white/[0.1] bg-white/[0.06] text-white/70 hover:bg-white/[0.1] hover:border-white/20 hover:text-white",
  primary:
    "bg-white text-void hover:bg-white/90 shadow-[0_0_0_1px_rgba(255,255,255,0.1),0_8px_24px_rgba(255,255,255,0.08)]",
  cyan: "border border-cyan-400/30 bg-cyan-400/10 text-cyan-200 hover:bg-cyan-400/20 hover:border-cyan-400/40 shadow-[0_0_20px_rgba(34,211,238,0.08)]",
  danger:
    "border border-red-400/20 bg-red-400/[0.08] text-red-300/80 hover:bg-red-400/15 hover:border-red-400/30",
  ghost: "text-white/50 hover:text-white hover:bg-white/[0.06]",
  subtle: "text-white/35 hover:text-white/65 hover:bg-white/[0.04]",
};

const sizeClasses: Record<Size, string> = {
  sm: "h-8 px-3.5 text-xs gap-1.5 rounded-lg",
  md: "h-10 px-4 text-sm gap-2 rounded-xl",
  lg: "h-12 px-6 text-[15px] gap-2.5 rounded-xl",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, children, variant = "default", size = "md", ...props }, ref) => (
    <button
      ref={ref}
      className={cn(
        "inline-flex items-center justify-center font-medium",
        "transition-all duration-200 ease-premium active:scale-[0.96]",
        "disabled:pointer-events-none disabled:opacity-40",
        "select-none outline-none",
        "focus-visible:ring-2 focus-visible:ring-cyan-400/50 focus-visible:ring-offset-1 focus-visible:ring-offset-void",
        variantClasses[variant],
        sizeClasses[size],
        className,
      )}
      {...props}
    >
      {children}
    </button>
  ),
);
Button.displayName = "Button";
