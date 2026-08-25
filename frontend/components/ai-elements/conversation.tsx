"use client";

// Adapted from Vercel's AI Elements (github.com/vercel/ai-elements) conversation.tsx,
// trimmed to this project's own Button/cn instead of shadcn/ui.

import { ArrowDown } from "lucide-react";
import { type ComponentProps, useCallback } from "react";
import { StickToBottom, useStickToBottomContext } from "use-stick-to-bottom";
import { cn } from "@/lib/utils";

export type ConversationProps = ComponentProps<typeof StickToBottom>;

export const Conversation = ({ className, ...props }: ConversationProps) => (
  <StickToBottom
    className={cn("relative flex-1 overflow-y-hidden", className)}
    initial="smooth"
    resize="smooth"
    role="log"
    {...props}
  />
);

export type ConversationContentProps = ComponentProps<typeof StickToBottom.Content>;

export const ConversationContent = ({ className, ...props }: ConversationContentProps) => (
  <StickToBottom.Content className={cn("flex flex-col gap-4 p-4", className)} {...props} />
);

export type ConversationEmptyStateProps = ComponentProps<"div"> & {
  title?: string;
  description?: string;
  icon?: React.ReactNode;
};

export const ConversationEmptyState = ({
  className,
  title = "No messages yet",
  description = "Start a conversation to see messages here",
  icon,
  children,
  ...props
}: ConversationEmptyStateProps) => (
  <div
    className={cn(
      "flex size-full flex-col items-center justify-center gap-3.5 p-8 text-center",
      className,
    )}
    {...props}
  >
    {children ?? (
      <>
        {icon && (
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-line bg-elevated text-ink-muted shadow-card">
            {icon}
          </div>
        )}
        <div className="space-y-1">
          <h3 className="text-[15px] font-semibold tracking-[-0.02em] text-ink">{title}</h3>
          {description && (
            <p className="max-w-sm text-[13px] leading-relaxed text-ink-muted">{description}</p>
          )}
        </div>
      </>
    )}
  </div>
);

export type ConversationScrollButtonProps = ComponentProps<"button">;

export const ConversationScrollButton = ({ className, ...props }: ConversationScrollButtonProps) => {
  const { isAtBottom, scrollToBottom } = useStickToBottomContext();

  const handleClick = useCallback(() => {
    void scrollToBottom();
  }, [scrollToBottom]);

  if (isAtBottom) return null;

  return (
    <button
      type="button"
      onClick={handleClick}
      className={cn(
        "absolute bottom-4 left-1/2 flex h-9 w-9 -translate-x-1/2 items-center justify-center rounded-full",
        "border border-line bg-surface text-ink-muted shadow-card transition hover:bg-elevated hover:text-ink",
        className,
      )}
      {...props}
    >
      <ArrowDown className="h-4 w-4" />
    </button>
  );
};
