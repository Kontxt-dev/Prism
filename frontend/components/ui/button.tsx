import { cn } from "@/lib/utils";
import { forwardRef, type ButtonHTMLAttributes } from "react";

type Variant = "default" | "primary" | "white" | "cyan" | "danger" | "ghost" | "subtle";
type Size = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

const variantClasses: Record<Variant, string> = {
  default:
    "border border-line bg-elevated text-ink-soft shadow-card hover:bg-surface-card hover:text-ink",
  primary:
    "bg-brand text-white shadow-btn hover:bg-brand-hover",
  white:
    "bg-grad-white text-black shadow-btn-white hover:brightness-[0.97]",
  cyan: "bg-brand text-white shadow-btn hover:bg-brand-hover",
  danger:
    "border border-red-500/25 bg-red-500/10 text-red-700 hover:bg-red-500/15 dark:text-red-300",
  ghost: "text-ink-muted hover:bg-elevated hover:text-ink",
  subtle: "text-ink-faint hover:bg-elevated hover:text-ink-muted",
};

const sizeClasses: Record<Size, string> = {
  sm: "h-8 px-3 text-[12px] gap-1.5 rounded-lg tracking-[0.01em]",
  md: "h-10 px-4 text-[13px] gap-2 rounded-lg tracking-[0.01em]",
  lg: "h-11 px-5 text-[14px] gap-2 rounded-lg tracking-[0.01em]",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, children, variant = "default", size = "md", ...props }, ref) => (
    <button
      ref={ref}
      className={cn(
        "inline-flex items-center justify-center font-medium",
        "transition-all duration-150 ease-premium active:scale-[0.98]",
        "disabled:pointer-events-none disabled:opacity-40",
        "select-none outline-none",
        "focus-visible:shadow-focus",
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
