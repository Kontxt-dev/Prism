import { cn } from "@/lib/utils";
import { forwardRef, type InputHTMLAttributes } from "react";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        "h-11 w-full rounded-xl border border-white/[0.1] bg-white/[0.04] px-4 text-sm text-white",
        "placeholder:text-white/25 transition-all duration-200",
        "focus:border-cyan-400/40 focus:bg-white/[0.07] focus:outline-none",
        "focus:shadow-[0_0_0_3px_rgba(34,211,238,0.08),inset_0_0_0_1px_rgba(34,211,238,0.2)]",
        "disabled:opacity-40 disabled:cursor-not-allowed",
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = "Input";
