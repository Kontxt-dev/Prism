"use client";

import { Reasoning } from "@/components/ai-elements/reasoning";
import {
  GrepFileCard,
  ReadFileCard,
  ToolCallCard,
  WorkItemCard,
  type GrepFileToolPart,
  type ReadFileToolPart,
  type SearchToolPart,
  type WorkItemToolPart,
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
  toolParts: Record<string, SearchToolPart | ReadFileToolPart | GrepFileToolPart | WorkItemToolPart>;
  reasoningBursts: Record<string, string>;
  activeReasoningKey: string | null;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      {order.map((item) => {
        if (item.kind === "reasoning") {
          const text = reasoningBursts[item.key] ?? "";
          if (!text) return null;
          return (
            <Reasoning
              key={item.key}
              text={text}
              isStreaming={item.key === activeReasoningKey}
              className="mb-0"
            />
          );
        }
        const part = toolParts[item.key];
        if (!part) return null;
        if (part.toolName === "read_file") {
          return <ReadFileCard key={item.key} part={part as ReadFileToolPart} spacious />;
        }
        if (part.toolName === "grep_files") {
          return <GrepFileCard key={item.key} part={part as GrepFileToolPart} spacious />;
        }
        if (
          part.toolName === "get_work_item" ||
          part.toolName === "search_work" ||
          part.toolName === "inspect_context"
        ) {
          return <WorkItemCard key={item.key} part={part as WorkItemToolPart} spacious />;
        }
        return <ToolCallCard key={item.key} part={part as SearchToolPart} spacious />;
      })}
    </div>
  );
}
