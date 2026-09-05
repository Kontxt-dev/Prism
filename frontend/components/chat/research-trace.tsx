"use client";

import { Reasoning } from "@/components/ai-elements/reasoning";
import {
  ReadFileCard,
  ToolCallCard,
  type ReadFileToolPart,
  type SearchToolPart,
} from "@/components/chat/tool-cards";

export interface ActivityItem {
  kind: "tool" | "reasoning";
  key: string;
}

export function ResearchTrace({
  order,
  toolParts,
  reasoningBursts,
  activeReasoningKey,
}: {
  order: ActivityItem[];
  toolParts: Record<string, SearchToolPart | ReadFileToolPart>;
  reasoningBursts: Record<string, string>;
  activeReasoningKey: string | null;
}) {
  return (
    <div className="flex flex-col gap-1">
      {order.map((item) => {
        if (item.kind === "reasoning") {
          const text = reasoningBursts[item.key] ?? "";
          if (!text) return null;
          return (
            <Reasoning key={item.key} text={text} isStreaming={item.key === activeReasoningKey} />
          );
        }
        const part = toolParts[item.key];
        if (!part) return null;
        if (part.toolName === "read_file") {
          return <ReadFileCard key={item.key} part={part as ReadFileToolPart} />;
        }
        return <ToolCallCard key={item.key} part={part as SearchToolPart} />;
      })}
    </div>
  );
}
