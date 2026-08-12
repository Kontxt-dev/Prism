"use client";

// Minimal, dependency-light stand-in for AI Elements' PromptInput.
// The real component (github.com/vercel/ai-elements) bundles file/screenshot
// attachments, a command palette, and model pickers on top of six shadcn/ui
// primitives this app doesn't have — more than this chat needs. This keeps
// the same component names/shape (PromptInput, PromptInputTextarea,
// PromptInputSubmit with a ChatStatus-aware icon) on top of this app's own
// Button/Textarea.

import type { ChatStatus } from "ai";
import { CornerDownLeft, Loader2, Square, X } from "lucide-react";
import { type ComponentProps, type FormEvent, forwardRef } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

export type PromptInputProps = Omit<ComponentProps<"form">, "onSubmit"> & {
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
};

export const PromptInput = ({ className, onSubmit, ...props }: PromptInputProps) => (
  <form
    onSubmit={(e) => {
      e.preventDefault();
      onSubmit(e);
    }}
    className={cn("flex items-end gap-2", className)}
    {...props}
  />
);

export type PromptInputTextareaProps = ComponentProps<typeof Textarea>;

export const PromptInputTextarea = forwardRef<HTMLTextAreaElement, PromptInputTextareaProps>(
  ({ onKeyDown, className, ...props }, ref) => (
    <Textarea
      ref={ref}
      name="message"
      onKeyDown={(e) => {
        onKeyDown?.(e);
        if (e.defaultPrevented) return;
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          e.currentTarget.form?.requestSubmit();
        }
      }}
      className={cn("flex-1", className)}
      {...props}
    />
  ),
);
PromptInputTextarea.displayName = "PromptInputTextarea";

export type PromptInputSubmitProps = ComponentProps<typeof Button> & {
  status?: ChatStatus;
};

export const PromptInputSubmit = ({ status, className, children, ...props }: PromptInputSubmitProps) => {
  const isGenerating = status === "submitted" || status === "streaming";

  let icon = <CornerDownLeft className="h-4 w-4" />;
  if (status === "submitted") icon = <Loader2 className="h-4 w-4 animate-spin" />;
  else if (status === "streaming") icon = <Square className="h-4 w-4" />;
  else if (status === "error") icon = <X className="h-4 w-4" />;

  return (
    <Button type="submit" variant="primary" size="md" className={className} {...props}>
      {children ?? (
        <>
          {icon}
          Send
        </>
      )}
    </Button>
  );
};
