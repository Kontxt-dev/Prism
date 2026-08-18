import { cn } from "@/lib/utils";
import { forwardRef, type TextareaHTMLAttributes } from "react";

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...props }, ref) => (
    <textarea
      ref={ref}
      className={cn(
        "min-h-[120px] w-full resize-y rounded-[10px] border border-line bg-elevated px-3.5 py-3 text-[14px] text-ink tracking-[-0.011em] shadow-card placeholder:text-ink-faint",
        "outline-none transition-all duration-200 hover:border-line-strong",
        "focus:border-brand/50 focus:bg-surface focus:shadow-focus",
        "disabled:cursor-not-allowed disabled:opacity-50",
        className,
      )}
      {...props}
    />
  ),
);
Textarea.displayName = "Textarea";
