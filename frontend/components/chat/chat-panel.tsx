"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { ChevronDown, ChevronUp, MessageCircle, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Conversation,
  ConversationContent,
  ConversationEmptyState,
  ConversationScrollButton,
} from "@/components/ai-elements/conversation";
import { Message, MessageContent, MessageResponse } from "@/components/ai-elements/message";
import { PromptInput, PromptInputSubmit, PromptInputTextarea } from "@/components/ai-elements/prompt-input";
import { chatApiUrl, getApiBaseUrl, type ChatMessageRecord } from "@/lib/api";

interface RetrievedContext {
  symbols?: { qualified_name?: string; file_path?: string; lines?: string; summary?: string }[];
  pack?: { definitions?: { qualified_name?: string; file_path?: string; start_line?: number; end_line?: number }[] };
  confidence?: number;
  query_class?: string | null;
  warnings?: string[];
  answerability?: { answerable?: boolean };
}

function toUIMessages(records: ChatMessageRecord[]): UIMessage[] {
  return records.map((m) => ({
    id: m.id,
    role: m.role,
    parts: [
      { type: "text", text: m.content },
      ...(m.retrieved_context
        ? [{ type: `data-context` as const, data: m.retrieved_context }]
        : []),
    ],
  })) as UIMessage[];
}

function getContextFromParts(message: UIMessage): RetrievedContext | null {
  const part = message.parts?.find((p) => (p as { type: string }).type === "data-context") as
    | { data: RetrievedContext }
    | undefined;
  return part?.data ?? null;
}

function getTextFromParts(message: UIMessage): string {
  return (message.parts ?? [])
    .filter((p): p is { type: "text"; text: string } => (p as { type: string }).type === "text")
    .map((p) => p.text)
    .join("");
}

interface SearchToolOutput {
  query?: string;
  confidence?: number;
  result_count?: number;
  files?: string[];
}

interface SearchToolPart {
  type: "dynamic-tool";
  toolName: string;
  toolCallId: string;
  state: "input-streaming" | "input-available" | "output-available" | "output-error";
  input?: { query?: string };
  output?: SearchToolOutput;
  errorText?: string;
}

function getToolParts(message: UIMessage): SearchToolPart[] {
  return (message.parts ?? []).filter(
    (p) =>
      (p as { type?: string }).type === "dynamic-tool" &&
      (p as { toolName?: string }).toolName === "search_codebase",
  ) as unknown as SearchToolPart[];
}

function ToolCallCard({ part }: { part: SearchToolPart }) {
  const query = part.input?.query ?? part.output?.query;
  const running = part.state === "input-streaming" || part.state === "input-available";
  const failed = part.state === "output-error";
  const done = part.state === "output-available";
  const files = part.output?.files ?? [];

  return (
    <div className="mb-2 w-full rounded-xl border border-line bg-elevated/40 px-3 py-2 text-[11px] text-ink-muted">
      <div className="flex items-center gap-2">
        <Search className={`h-3.5 w-3.5 ${running ? "animate-pulse" : ""}`} />
        <span>
          {running && `Searching codebase${query ? ` for "${query}"` : "…"}`}
          {done &&
            `Searched codebase${query ? ` for "${query}"` : ""} — ${part.output?.result_count ?? 0} result${part.output?.result_count === 1 ? "" : "s"}`}
          {failed && `Search failed${query ? ` for "${query}"` : ""}`}
        </span>
        {done && typeof part.output?.confidence === "number" && (
          <span className="badge-muted text-[10px]">confidence {part.output.confidence.toFixed(2)}</span>
        )}
      </div>
      {done && files.length > 0 && (
        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-ink-faint">
          {files.map((f, i) => (
            <li key={i}>{f}</li>
          ))}
        </ul>
      )}
      {failed && part.errorText && <p className="mt-1 text-red-600">{part.errorText}</p>}
    </div>
  );
}

function CitationsPanel({ context }: { context: RetrievedContext }) {
  const [open, setOpen] = useState(false);
  const symbols = context.symbols ?? [];
  const definitions = context.pack?.definitions ?? [];
  const warnings = context.warnings ?? [];
  if (!symbols.length && !definitions.length && !warnings.length) return null;

  return (
    <div className="mt-2 w-full rounded-xl border border-line bg-elevated/40">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-[11px] font-medium text-ink-muted"
      >
        <span className="flex items-center gap-2">
          Evidence · {symbols.length} symbol{symbols.length === 1 ? "" : "s"}
          {typeof context.confidence === "number" && (
            <span className="badge-muted text-[10px]">confidence {context.confidence.toFixed(2)}</span>
          )}
          {context.answerability?.answerable === false && (
            <span className="badge-muted text-[10px]">insufficient</span>
          )}
        </span>
        {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
      </button>
      {open && (
        <div className="space-y-2 border-t border-line px-3 py-2.5">
          {symbols.slice(0, 8).map((s, i) => (
            <div key={i} className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-[11px] text-ink-soft">
              <p className="font-medium text-ink">{s.qualified_name || s.file_path}</p>
              <p className="text-ink-muted">
                {s.file_path}
                {s.lines ? `:${s.lines}` : ""}
              </p>
              {s.summary && <p className="mt-0.5 text-ink-faint">{s.summary}</p>}
            </div>
          ))}
          {warnings.length > 0 && (
            <ul className="list-disc space-y-1 pl-4 text-[11px] text-amber-700">
              {warnings.slice(0, 4).map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function ChatPanel({
  conversationId,
  accessToken,
  initialMessages,
  initialDraft,
  onDraftConsumed,
  onFirstMessage,
}: {
  conversationId: string;
  accessToken: string;
  initialMessages: ChatMessageRecord[];
  initialDraft?: string | null;
  onDraftConsumed?: () => void;
  onFirstMessage?: () => void;
}) {
  const [input, setInput] = useState("");
  const draftSentRef = useRef(false);

  const transport = useMemo(
    () =>
      new DefaultChatTransport({
        api: chatApiUrl(`/conversations/${conversationId}/messages`),
        headers: () => {
          const headers: Record<string, string> = { Authorization: `Bearer ${accessToken}` };
          if (getApiBaseUrl().includes("ngrok")) headers["ngrok-skip-browser-warning"] = "true";
          return headers;
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [conversationId, accessToken],
  );

  const { messages, sendMessage, status, error } = useChat({
    id: conversationId,
    transport,
    messages: toUIMessages(initialMessages),
  });

  useEffect(() => {
    if (initialDraft && !draftSentRef.current) {
      draftSentRef.current = true;
      void sendMessage({ text: initialDraft });
      onDraftConsumed?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialDraft]);

  const busy = status === "submitted" || status === "streaming";

  const submit = () => {
    const text = input.trim();
    if (!text || busy) return;
    const isFirst = messages.length === 0;
    setInput("");
    void sendMessage({ text });
    if (isFirst) onFirstMessage?.();
  };

  return (
    <div className="flex h-full flex-col">
      <Conversation>
        <ConversationContent className="mx-auto w-full max-w-3xl">
          {messages.length === 0 && (
            <ConversationEmptyState
              icon={<MessageCircle className="h-8 w-8" strokeWidth={1.5} />}
              title="No messages yet"
              description="Ask anything about this project to get started."
            />
          )}
          {messages.map((message) => {
            const context = getContextFromParts(message);
            const text = getTextFromParts(message);
            const toolParts = getToolParts(message);
            const isLast = message.id === messages[messages.length - 1]?.id;
            return (
              <Message key={message.id} from={message.role}>
                <MessageContent>
                  {toolParts.map((part) => (
                    <ToolCallCard key={part.toolCallId} part={part} />
                  ))}
                  <MessageResponse>{text || (busy && isLast ? "…" : "")}</MessageResponse>
                </MessageContent>
                {context && message.role === "assistant" && <CitationsPanel context={context} />}
              </Message>
            );
          })}
          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
              {error.message || "Something went wrong. Please retry."}
            </div>
          )}
        </ConversationContent>
        <ConversationScrollButton />
      </Conversation>

      <div className="shrink-0 border-t border-line px-6 py-4">
        <PromptInput
          onSubmit={submit}
          className="mx-auto max-w-3xl"
        >
          <PromptInputTextarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Message this project…"
            className="min-h-[52px]"
            disabled={busy}
          />
          <PromptInputSubmit status={status} disabled={busy || !input.trim()} />
        </PromptInput>
      </div>
    </div>
  );
}
