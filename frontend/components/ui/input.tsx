import { cn } from "@/lib/utils";
import { forwardRef, type InputHTMLAttributes } from "react";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        "h-11 w-full rounded-xl border border-white/[0.1] bg-white/[0.04] px-4 text-sm text-white",
        "placeholder:text-white/30 transition-colors duration-300",
        "focus:border-white/[0.2] focus:bg-white/[0.06] focus:outline-none",
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = "Input";
