"use client";

// Adapted from Vercel's AI Elements (github.com/vercel/ai-elements) message.tsx,
// trimmed to the parts this app uses (no branching/tooltips/actions yet).

import type { UIMessage } from "ai";
import { type ComponentProps, type HTMLAttributes, memo } from "react";
import { Streamdown } from "streamdown";
import { cn } from "@/lib/utils";

export type MessageProps = {
  from: UIMessage["role"];
  className?: string;
  children?: React.ReactNode;
};

export const Message = ({ className, from, children }: MessageProps) => (
  <div
    className={cn(
      "group flex w-full max-w-[95%] flex-col gap-2",
      from === "user" ? "is-user ml-auto justify-end" : "is-assistant",
      className,
    )}
  >
    {children}
  </div>
);

export type MessageContentProps = HTMLAttributes<HTMLDivElement>;

export const MessageContent = ({ children, className, ...props }: MessageContentProps) => (
  <div
    className={cn(
      "flex w-fit min-w-0 max-w-full flex-col gap-2 overflow-hidden text-[13.5px] leading-relaxed tracking-[-0.011em]",
      "group-[.is-user]:ml-auto group-[.is-user]:rounded-[12px] group-[.is-user]:bg-brand group-[.is-user]:px-4 group-[.is-user]:py-2.5 group-[.is-user]:text-white group-[.is-user]:shadow-btn",
      "group-[.is-assistant]:w-full group-[.is-assistant]:rounded-[12px] group-[.is-assistant]:border group-[.is-assistant]:border-line group-[.is-assistant]:bg-surface group-[.is-assistant]:px-4 group-[.is-assistant]:py-3 group-[.is-assistant]:text-ink group-[.is-assistant]:shadow-card",
      className,
    )}
    {...props}
  >
    {children}
  </div>
);

export type MessageResponseProps = ComponentProps<typeof Streamdown>;

export const MessageResponse = memo(
  ({ className, ...props }: MessageResponseProps) => (
    <Streamdown
      className={cn("size-full [&>*:first-child]:mt-0 [&>*:last-child]:mb-0", className)}
      {...props}
    />
  ),
  (prev, next) => prev.children === next.children,
);
MessageResponse.displayName = "MessageResponse";
