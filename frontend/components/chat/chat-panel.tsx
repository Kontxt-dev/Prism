"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { ChevronDown, ChevronUp, MessageCircle, PenLine, Search } from "lucide-react";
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
import { cn } from "@/lib/utils";

interface RetrievedContext {
  symbols?: { qualified_name?: string; file_path?: string; lines?: string; summary?: string }[];
  pack?: { definitions?: { qualified_name?: string; file_path?: string; start_line?: number; end_line?: number }[] };
  confidence?: number;
  query_class?: string | null;
  warnings?: string[];
  answerability?: { answerable?: boolean };
}

function toUIMessages(records: ChatMessageRecord[]): UIMessage[] {
  return records.map((m) => {
    const canvasEdits = (m.retrieved_context as { canvas_edits?: CanvasEditHunk[] } | null)
      ?.canvas_edits;
    return {
      id: m.id,
      role: m.role,
      parts: [
        { type: "text", text: m.content },
        ...(m.retrieved_context
          ? [{ type: `data-context` as const, data: m.retrieved_context }]
          : []),
        ...(canvasEdits && canvasEdits.length > 0
          ? [
              {
                type: "dynamic-tool" as const,
                toolName: "propose_canvas_edit",
                toolCallId: `restored-${m.id}`,
                state: "input-available" as const,
                input: { edits: canvasEdits },
              },
            ]
          : []),
      ],
    };
  }) as UIMessage[];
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
    <div className="mb-2 w-full border-l-2 border-line pl-2.5 text-[11px] text-ink-muted">
      <div className="flex items-center gap-2">
        <Search className={`h-3.5 w-3.5 shrink-0 ${running ? "animate-pulse" : ""}`} />
        <span>
          {running && `Searching codebase${query ? ` for "${query}"` : "…"}`}
          {done &&
            `Searched codebase${query ? ` for "${query}"` : ""} — ${part.output?.result_count ?? 0} result${part.output?.result_count === 1 ? "" : "s"}`}
          {failed && `Search failed${query ? ` for "${query}"` : ""}`}
        </span>
        {done && typeof part.output?.confidence === "number" && (
          <span className="text-[10px] text-ink-faint">confidence {part.output.confidence.toFixed(2)}</span>
        )}
      </div>
      {done && files.length > 0 && (
        <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[10.5px] text-ink-faint">
          {files.map((f, i) => (
            <li key={i}>{f}</li>
          ))}
        </ul>
      )}
      {failed && part.errorText && <p className="mt-1 text-red-600">{part.errorText}</p>}
    </div>
  );
}

interface CanvasEditHunk {
  find?: string;
  replace?: string;
  reason?: string;
}

interface EditProposalPart {
  type: "dynamic-tool";
  toolName: "propose_canvas_edit";
  toolCallId: string;
  state: "input-streaming" | "input-available" | "output-available" | "output-error";
  input?: { edits?: CanvasEditHunk[] };
}

function getEditProposalParts(message: UIMessage): EditProposalPart[] {
  return (message.parts ?? []).filter(
    (p) =>
      (p as { type?: string }).type === "dynamic-tool" &&
      (p as { toolName?: string }).toolName === "propose_canvas_edit",
  ) as unknown as EditProposalPart[];
}

type HunkResolution = "accepted" | "rejected" | "stale";

function EditHunkCard({
  edit,
  resolution,
  onAccept,
  onReject,
  showReason,
  autoApply,
}: {
  edit: Required<Pick<CanvasEditHunk, "find" | "replace">> & CanvasEditHunk;
  resolution: HunkResolution | null;
  onAccept: () => void;
  onReject: () => void;
  showReason: boolean;
  autoApply?: boolean;
}) {
  const pending = resolution === null;
  return (
    <div className={cn("py-1.5", !showReason && "border-l-2 border-line pl-2.5")}>
      {showReason && edit.reason && <p className="mb-1 text-[10.5px] text-ink-muted">{edit.reason}</p>}
      <div className="overflow-hidden rounded-md">
        <div className="border-l-2 border-red-400 bg-red-500/5 px-2 py-1 text-red-700 [&_*]:!text-inherit">
          <MessageResponse className="text-[12px] line-through decoration-red-400/60">
            {edit.find}
          </MessageResponse>
        </div>
        <div className="border-l-2 border-emerald-400 bg-emerald-500/5 px-2 py-1 text-emerald-700 [&_*]:!text-inherit">
          <MessageResponse className="text-[12px]">{edit.replace}</MessageResponse>
        </div>
      </div>
      {pending && autoApply ? (
        <p className="mt-1.5 text-[10.5px] text-ink-faint">Applying…</p>
      ) : pending ? (
        <div className="mt-1.5 flex gap-3 text-[11px] font-medium">
          <button type="button" onClick={onAccept} className="text-brand hover:underline">
            Accept
          </button>
          <button type="button" onClick={onReject} className="text-ink-muted hover:underline">
            Reject
          </button>
        </div>
      ) : (
        <p className="mt-1.5 text-[10.5px] text-ink-faint">
          {resolution === "accepted" && (autoApply ? "✓ Auto-applied" : "✓ Applied")}
          {resolution === "rejected" && "✗ Dismissed"}
          {resolution === "stale" && "No longer matches the canvas — it may have already changed."}
        </p>
      )}
    </div>
  );
}

function EditProposalCard({
  part,
  onApply,
  autoApply,
}: {
  part: EditProposalPart;
  onApply?: (edits: { find: string; replace: string }[]) => boolean;
  autoApply?: boolean;
}) {
  const edits = (part.input?.edits ?? []).filter(
    (e): e is Required<Pick<CanvasEditHunk, "find" | "replace">> & CanvasEditHunk => !!e.find,
  );
  const [resolutions, setResolutions] = useState<Record<number, HunkResolution>>({});
  const pendingIndices = edits.map((_, i) => i).filter((i) => !(i in resolutions));
  const allResolved = edits.length > 0 && pendingIndices.length === 0;

  const acceptIndices = (indices: number[]) => {
    const targets = indices.map((i) => edits[i]);
    const applied = onApply?.(targets.map((e) => ({ find: e.find, replace: e.replace ?? "" })));
    setResolutions((prev) => {
      const next = { ...prev };
      for (const i of indices) next[i] = applied ? "accepted" : "stale";
      return next;
    });
  };
  const rejectIndices = (indices: number[]) => {
    setResolutions((prev) => {
      const next = { ...prev };
      for (const i of indices) next[i] = "rejected";
      return next;
    });
  };

  useEffect(() => {
    if (autoApply && pendingIndices.length > 0) {
      acceptIndices(pendingIndices);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoApply, edits.length]);

  if (edits.length === 0) return null;

  return (
    <div className="mb-2 w-full text-[11.5px]">
      <div className="flex items-center justify-between gap-2 text-ink-muted">
        <span className="flex items-center gap-2">
          <PenLine className="h-3.5 w-3.5" />
          {edits.length === 1
            ? edits[0].reason || "Proposed edit to the canvas"
            : `Proposed ${edits.length} edits to the canvas`}
        </span>
        {edits.length > 1 && !allResolved && !autoApply && (
          <span className="flex shrink-0 items-center gap-2 text-[10.5px] font-medium">
            <button
              type="button"
              onClick={() => acceptIndices(pendingIndices)}
              className="text-brand hover:underline"
            >
              Accept all
            </button>
            <button
              type="button"
              onClick={() => rejectIndices(pendingIndices)}
              className="text-ink-muted hover:underline"
            >
              Reject all
            </button>
          </span>
        )}
      </div>
      <div className={cn("mt-1", edits.length > 1 && "divide-y divide-line")}>
        {edits.map((edit, i) => (
          <EditHunkCard
            key={i}
            edit={edit}
            resolution={resolutions[i] ?? null}
            onAccept={() => acceptIndices([i])}
            onReject={() => rejectIndices([i])}
            showReason={edits.length > 1}
            autoApply={autoApply}
          />
        ))}
      </div>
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
        <div className="divide-y divide-line border-t border-line px-3 py-1">
          {symbols.slice(0, 8).map((s, i) => (
            <div key={i} className="py-1.5 text-[11px] text-ink-soft">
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
  prefillText,
  onPrefillConsumed,
  emptyStateTitle,
  emptyStateDescription,
  onApplyCanvasEdit,
  autoApplyCanvasEdits,
}: {
  conversationId: string;
  accessToken: string;
  initialMessages: ChatMessageRecord[];
  initialDraft?: string | null;
  onDraftConsumed?: () => void;
  onFirstMessage?: () => void;
  /** Inserted into the composer without sending — e.g. a quoted canvas selection. */
  prefillText?: string | null;
  onPrefillConsumed?: () => void;
  emptyStateTitle?: string;
  emptyStateDescription?: string;
  /** When set, the assistant can propose canvas edits and this applies an accepted batch. */
  onApplyCanvasEdit?: (edits: { find: string; replace: string }[]) => boolean;
  /** When true, proposed canvas edits apply immediately instead of waiting for Accept. */
  autoApplyCanvasEdits?: boolean;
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

  const [statusState, setStatusState] = useState<"thinking" | "searching" | null>(null);

  const { messages, sendMessage, status, error } = useChat({
    id: conversationId,
    transport,
    messages: toUIMessages(initialMessages),
    onData: (dataPart) => {
      if (dataPart.type !== "data-status") return;
      const state = (dataPart.data as { state?: string })?.state;
      setStatusState(state === "thinking" || state === "searching" ? state : null);
    },
  });

  useEffect(() => {
    if (initialDraft && !draftSentRef.current) {
      draftSentRef.current = true;
      void sendMessage({ text: initialDraft });
      onDraftConsumed?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialDraft]);

  useEffect(() => {
    if (!prefillText) return;
    setInput((prev) => (prev ? `${prev}\n\n${prefillText}` : prefillText));
    onPrefillConsumed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefillText]);

  const busy = status === "submitted" || status === "streaming";

  useEffect(() => {
    if (!busy) setStatusState(null);
  }, [busy]);

  const submit = () => {
    const text = input.trim();
    if (!text || busy) return;
    const isFirst = messages.length === 0;
    setInput("");
    setStatusState("thinking");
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
              title={emptyStateTitle ?? "No messages yet"}
              description={emptyStateDescription ?? "Ask anything about this project to get started."}
            />
          )}
          {messages.map((message) => {
            const context = getContextFromParts(message);
            const text = getTextFromParts(message);
            const toolParts = getToolParts(message);
            const editParts = getEditProposalParts(message);
            const isLast = message.id === messages[messages.length - 1]?.id;
            return (
              <Message key={message.id} from={message.role}>
                <MessageContent>
                  {toolParts.map((part) => (
                    <ToolCallCard key={part.toolCallId} part={part} />
                  ))}
                  {editParts.map((part) => (
                    <EditProposalCard
                      key={part.toolCallId}
                      part={part}
                      onApply={onApplyCanvasEdit}
                      autoApply={autoApplyCanvasEdits}
                    />
                  ))}
                  {busy && isLast && !text ? (
                    <p className="flex items-center gap-1.5 text-[12.5px] text-ink-muted">
                      <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-brand" />
                      {statusState === "searching" ? "Searching codebase…" : "Thinking…"}
                    </p>
                  ) : (
                    <MessageResponse>{text}</MessageResponse>
                  )}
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
