"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { ChevronDown, ChevronUp, Link2, MessageCircle, PenLine, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Conversation,
  ConversationContent,
  ConversationEmptyState,
  ConversationScrollButton,
} from "@/components/ai-elements/conversation";
import { Message, MessageContent, MessageResponse } from "@/components/ai-elements/message";
import { PromptInput, PromptInputSubmit, PromptInputTextarea } from "@/components/ai-elements/prompt-input";
import { chatApiUrl, getApiBaseUrl, type ChatMessageRecord, type WorkPin } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  getTraceParts,
  GrepFileCard,
  ReadFileCard,
  ToolCallCard,
  WorkItemCard,
  type GrepFileToolPart,
  type ReadFileToolPart,
  type SearchToolPart,
  type WorkItemToolPart,
} from "@/components/chat/tool-cards";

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

const _STATUS_LABELS: Record<string, string> = {
  searching: "Searching codebase…",
  "reading file": "Reading file…",
  "searching work items": "Searching work items…",
  "inspecting context": "Inspecting work item…",
  grounding: "Grounding answer…",
  continuing: "Continuing answer…",
  streaming: "Writing answer…",
  thinking: "Thinking…",
};

function statusBusyLabel(state: string | null): string {
  if (!state) return "Thinking…";
  if (_STATUS_LABELS[state]) return _STATUS_LABELS[state];
  if (state.startsWith("fetching work item")) return "Fetching work item…";
  return `${state.charAt(0).toUpperCase()}${state.slice(1)}…`;
}

function getTextFromParts(message: UIMessage): string {
  return (message.parts ?? [])
    .filter((p): p is { type: "text"; text: string } => (p as { type: string }).type === "text")
    .map((p) => p.text)
    .join("");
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

function summarizeResolutions(total: number, resolutions: Record<number, HunkResolution>): string {
  const values = Object.values(resolutions);
  const accepted = values.filter((r) => r === "accepted").length;
  const rejected = values.filter((r) => r === "rejected").length;
  const stale = values.filter((r) => r === "stale").length;
  const plural = total === 1 ? "" : "s";
  if (accepted === total) return `${total} edit${plural} applied`;
  if (rejected === total) return `${total} edit${plural} dismissed`;
  const parts: string[] = [];
  if (accepted) parts.push(`${accepted} applied`);
  if (rejected) parts.push(`${rejected} dismissed`);
  if (stale) parts.push(`${stale} out of date`);
  return parts.join(", ");
}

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
  const [collapsed, setCollapsed] = useState(false);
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

  useEffect(() => {
    if (!allResolved) return;
    // Brief pause so the ✓/✗ confirmation is visible before the block tucks itself away.
    const timer = setTimeout(() => setCollapsed(true), 900);
    return () => clearTimeout(timer);
  }, [allResolved]);

  if (edits.length === 0) return null;

  return (
    <div className="mb-2 w-full text-[11.5px]">
      {allResolved ? (
        <button
          type="button"
          onClick={() => setCollapsed((v) => !v)}
          className="flex w-full items-center justify-between gap-2 text-left text-ink-muted"
        >
          <span className="flex items-center gap-2">
            <PenLine className="h-3.5 w-3.5" />
            {summarizeResolutions(edits.length, resolutions)}
          </span>
          {collapsed ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0" />
          ) : (
            <ChevronUp className="h-3.5 w-3.5 shrink-0" />
          )}
        </button>
      ) : (
        <div className="flex items-center justify-between gap-2 text-ink-muted">
          <span className="flex items-center gap-2">
            <PenLine className="h-3.5 w-3.5" />
            {edits.length === 1
              ? edits[0].reason || "Proposed edit to the canvas"
              : `Proposed ${edits.length} edits to the canvas`}
          </span>
          {edits.length > 1 && !autoApply && (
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
      )}
      {!collapsed && (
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
      )}
    </div>
  );
}

function PinsBar({ pins, onRemovePin }: { pins: WorkPin[]; onRemovePin?: (pin: WorkPin) => void }) {
  if (pins.length === 0) return null;

  return (
    <div className="flex flex-wrap gap-2 border-b border-line px-6 py-3">
      {pins.map((pin) => (
        <div
          key={pin.value}
          className="inline-flex items-center gap-1.5 rounded-full bg-elevated px-3 py-1 text-[11px] font-medium text-ink"
        >
          <Link2 className="h-3 w-3 text-ink-muted" />
          <span>{pin.display}</span>
          {onRemovePin && (
            <button
              type="button"
              onClick={() => onRemovePin(pin)}
              className="ml-0.5 text-ink-muted hover:text-ink"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

export function ChatPanel({
  conversationId,
  accessToken,
  initialMessages,
  pinnedWorkKeys,
  initialDraft,
  onDraftConsumed,
  onFirstMessage,
  onTitleUpdate,
  prefillText,
  onPrefillConsumed,
  emptyStateTitle,
  emptyStateDescription,
  onApplyCanvasEdit,
  autoApplyCanvasEdits,
  evalReply = false,
  onEvalReplyConsumed,
}: {
  conversationId: string;
  accessToken: string;
  initialMessages: ChatMessageRecord[];
  pinnedWorkKeys?: { pins: WorkPin[] } | null;
  initialDraft?: string | null;
  onDraftConsumed?: () => void;
  onFirstMessage?: () => void;
  onTitleUpdate?: (title: string) => void;
  /** Inserted into the composer without sending — e.g. a quoted canvas selection. */
  prefillText?: string | null;
  onPrefillConsumed?: () => void;
  emptyStateTitle?: string;
  emptyStateDescription?: string;
  /** When set, the assistant can propose canvas edits and this applies an accepted batch. */
  onApplyCanvasEdit?: (edits: { find: string; replace: string }[]) => boolean;
  /** When true, proposed canvas edits apply immediately instead of waiting for Accept. */
  autoApplyCanvasEdits?: boolean;
  evalReply?: boolean;
  onEvalReplyConsumed?: () => void;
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

  const [statusState, setStatusState] = useState<string | null>(null);

  const onTitleUpdateRef = useRef(onTitleUpdate);
  useEffect(() => {
    onTitleUpdateRef.current = onTitleUpdate;
  }, [onTitleUpdate]);

  // When evalReply is active for a fresh seeded conversation (single user message, no assistant yet),
  // exclude that message from useChat's initial state so that sendMessage({ text: seed }) provides the single user bubble.
  const hasSeededSingleUser =
    Boolean(evalReply) &&
    initialMessages.filter((m) => m.role === "user").length === 1 &&
    initialMessages.filter((m) => m.role === "assistant").length === 0;

  const { messages, sendMessage, status, error } = useChat({
    id: conversationId,
    transport,
    messages: toUIMessages(hasSeededSingleUser ? [] : initialMessages),
    onData: (dataPart) => {
      if (dataPart.type === "data-title") {
        const title = (dataPart.data as { title?: string })?.title;
        if (title) onTitleUpdateRef.current?.(title);
        return;
      }
      if (dataPart.type !== "data-status") return;
      const state = (dataPart.data as { state?: string })?.state;
      setStatusState(state && state.trim() ? state : null);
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
    if (!evalReply || draftSentRef.current) return;
    const users = initialMessages.filter((m) => m.role === "user");
    const assistants = initialMessages.filter((m) => m.role === "assistant");
    const seed = users[0]?.content?.trim();
    if (users.length === 1 && assistants.length === 0 && seed) {
      draftSentRef.current = true;
      onEvalReplyConsumed?.();
      void sendMessage({ text: seed });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evalReply, initialMessages]);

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

  const pins = pinnedWorkKeys?.pins ?? [];

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <Conversation>
        <PinsBar pins={pins} />
        <ConversationContent className="mx-auto w-full max-w-5xl">
          {messages.length === 0 && (
            <ConversationEmptyState
              icon={<MessageCircle className="h-8 w-8" strokeWidth={1.5} />}
              title={emptyStateTitle ?? "No messages yet"}
              description={emptyStateDescription ?? "Ask anything about this project to get started."}
            />
          )}
          {messages.map((message) => {
            const text = getTextFromParts(message);
            const traceParts = getTraceParts(message);
            const editParts = getEditProposalParts(message);
            const isLast = message.id === messages[messages.length - 1]?.id;
            return (
              <Message key={message.id} from={message.role}>
                <MessageContent>
                  {traceParts.map((part) => {
                    if (part.toolName === "read_file") {
                      return <ReadFileCard key={part.toolCallId} part={part as ReadFileToolPart} />;
                    }
                    if (part.toolName === "grep_files") {
                      return <GrepFileCard key={part.toolCallId} part={part as GrepFileToolPart} />;
                    }
                    if (
                      part.toolName === "get_work_item" ||
                      part.toolName === "search_work" ||
                      part.toolName === "inspect_context"
                    ) {
                      return <WorkItemCard key={part.toolCallId} part={part as WorkItemToolPart} />;
                    }
                    return <ToolCallCard key={part.toolCallId} part={part as SearchToolPart} />;
                  })}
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
                      {statusBusyLabel(statusState)}
                    </p>
                  ) : (
                    <MessageResponse>{text}</MessageResponse>
                  )}
                </MessageContent>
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

      <div className="shrink-0 border-t border-line bg-surface/60 px-5 py-4">
        <PromptInput onSubmit={submit} className="composer-shell mx-auto max-w-4xl gap-2 p-2">
          <PromptInputTextarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Message this project…"
            className="min-h-[52px] border-0 bg-transparent shadow-none focus:shadow-none"
            disabled={busy}
          />
          <PromptInputSubmit status={status} disabled={busy || !input.trim()} />
        </PromptInput>
      </div>
    </div>
  );
}
