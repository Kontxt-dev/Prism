import { cn } from "@/lib/utils";
import { forwardRef, type InputHTMLAttributes } from "react";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        "h-11 w-full rounded-lg border border-line bg-elevated px-3.5 text-[14px] text-ink tracking-[-0.011em]",
        "placeholder:text-ink-faint transition-all duration-200",
        "hover:border-line-strong",
        "focus:border-brand/55 focus:bg-surface focus:outline-none focus:shadow-focus",
        "disabled:cursor-not-allowed disabled:opacity-50",
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = "Input";
