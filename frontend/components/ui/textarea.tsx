import { cn } from "@/lib/utils";
import { forwardRef, type TextareaHTMLAttributes } from "react";

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...props }, ref) => (
    <textarea
      ref={ref}
      className={cn(
        "min-h-[120px] w-full resize-y rounded-xl border border-white/[0.08] bg-white/[0.03] px-4 py-3 text-sm text-white placeholder:text-white/30",
        "outline-none transition-colors focus:border-kontxt-blue/40 focus:ring-1 focus:ring-kontxt-blue/20",
        className,
      )}
      {...props}
    />
  ),
);
Textarea.displayName = "Textarea";
