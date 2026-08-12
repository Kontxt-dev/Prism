"use client";

import { ChevronDown, ChevronUp, MessageSquareText, Sparkles } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { PromptInput, PromptInputSubmit, PromptInputTextarea } from "@/components/ai-elements/prompt-input";
import { ChatPanel } from "@/components/chat/chat-panel";
import { CanvasPane, type CanvasPaneHandle } from "@/components/chat/canvas-pane";
import {
  chatApiUrl,
  createChatConversation,
  formatApiError,
  getApiBaseUrl,
  updateCanvasContent,
  type ChatConversationDetail,
} from "@/lib/api";
import { parseAiSdkStream } from "@/lib/ai-sdk-stream";

type Phase = "idle" | "generating" | "ready";

const AUTO_APPLY_STORAGE_KEY = "prism_enhance_auto_apply";

export function EnhancePanel({
  accessToken,
  projectId,
  projectName,
  initialConversation,
  onEnhanced,
}: {
  accessToken: string;
  projectId: string;
  projectName?: string;
  initialConversation?: ChatConversationDetail | null;
  onEnhanced?: () => void;
}) {
  const [conversationId, setConversationId] = useState<string | null>(
    initialConversation?.id ?? null,
  );
  const [canvasText, setCanvasText] = useState(initialConversation?.canvas_content ?? "");
  const [phase, setPhase] = useState<Phase>(initialConversation?.canvas_content ? "ready" : "idle");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [quoted, setQuoted] = useState<string | null>(null);
  const [statusState, setStatusState] = useState<string | null>(null);
  const [autoApply, setAutoApply] = useState(false);
  const [originalRequest, setOriginalRequest] = useState<string | null>(
    initialConversation?.messages?.[0]?.content ?? null,
  );
  const [showOriginalRequest, setShowOriginalRequest] = useState(false);
  const canvasRef = useRef<CanvasPaneHandle>(null);
  const draftInputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    setAutoApply(window.localStorage.getItem(AUTO_APPLY_STORAGE_KEY) === "1");
  }, []);

  const toggleAutoApply = () => {
    setAutoApply((prev) => {
      const next = !prev;
      if (typeof window !== "undefined") {
        window.localStorage.setItem(AUTO_APPLY_STORAGE_KEY, next ? "1" : "0");
      }
      return next;
    });
  };

  const initialMessages = (initialConversation?.messages ?? []).slice(2);

  const handleApplyCanvasEdit = useCallback(
    (edits: { find: string; replace: string }[]) => canvasRef.current?.applyEdits(edits) ?? false,
    [],
  );

  const generate = useCallback(
    async (draftText: string) => {
      setError(null);
      setStatusState("searching");
      setPhase("generating");
      setCanvasText("");
      setOriginalRequest(draftText);
      setShowOriginalRequest(false);

      try {
        let convId = conversationId;
        if (!convId) {
          const conversation = await createChatConversation(accessToken, {
            project_id: projectId,
            mode: "enhance",
          });
          convId = conversation.id;
          setConversationId(convId);
        }

        const headers: Record<string, string> = {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": "application/json",
        };
        if (getApiBaseUrl().includes("ngrok")) headers["ngrok-skip-browser-warning"] = "true";

        const res = await fetch(chatApiUrl(`/conversations/${convId}/canvas/generate`), {
          method: "POST",
          headers,
          body: JSON.stringify({ draft_text: draftText }),
        });

        let accumulated = "";
        let streamError: string | null = null;
        await parseAiSdkStream(res, {
          onTextDelta: (delta) => {
            accumulated += delta;
            setCanvasText(accumulated);
          },
          onStatus: (state) => setStatusState(state),
          onError: (message) => {
            streamError = message;
          },
        });

        if (streamError) throw new Error(streamError);
        setPhase("ready");
        onEnhanced?.();
      } catch (err) {
        setError(formatApiError(err, "Failed to generate the prompt"));
        setPhase("idle");
      } finally {
        setStatusState(null);
      }
    },
    [accessToken, projectId, conversationId, onEnhanced],
  );

  const submitDraft = () => {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    void generate(text);
  };

  const examplePrompts = [
    "Add a new API endpoint for…",
    "Fix a bug where…",
    "Refactor this to…",
    "Write tests for…",
  ];

  const fillExample = (text: string) => {
    setDraft(text);
    requestAnimationFrame(() => {
      const el = draftInputRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    });
  };

  const handleSaveCanvas = useCallback(
    (content: string) => {
      setCanvasText(content);
      if (!conversationId) return;
      void updateCanvasContent(accessToken, conversationId, content).catch(() => {});
    },
    [accessToken, conversationId],
  );

  if (phase === "idle") {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-7 px-6">
        <div className="flex flex-col items-center gap-3 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-brand/10">
            <Sparkles className="h-6 w-6 text-brand" strokeWidth={1.75} />
          </div>
          <div className="space-y-1">
            <p className="font-display text-[20px] font-semibold text-ink">
              {projectName ? `Enhance a prompt for ${projectName}` : "Enhance a prompt"}
            </p>
            <p className="max-w-sm text-[13px] text-ink-muted">
              Describe what you want — Prism composes a clear, evidence-grounded prompt you can
              hand to any coding agent, and you can keep refining it here.
            </p>
          </div>
        </div>
        {error && (
          <div className="max-w-md rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
            {error}
          </div>
        )}
        <div className="w-full max-w-2xl space-y-3">
          <PromptInput onSubmit={submitDraft}>
            <PromptInputTextarea
              ref={draftInputRef}
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="Describe what you want to build or fix…"
              className="min-h-[56px]"
            />
            <PromptInputSubmit disabled={!draft.trim()} />
          </PromptInput>
          <div className="flex flex-wrap items-center justify-center gap-1.5">
            {examplePrompts.map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => fillExample(example)}
                className="rounded-full border border-line px-2.5 py-1 text-[11px] text-ink-muted transition hover:border-brand/40 hover:text-ink"
              >
                {example}
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      {error && (
        <div className="mx-5 mt-3 shrink-0 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
          {error}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <div className="min-h-0 flex-[65] p-4">
          <CanvasPane
            ref={canvasRef}
            content={canvasText}
            mode={phase === "generating" ? "streaming" : "editable"}
            onSave={phase === "ready" ? handleSaveCanvas : undefined}
            onQuote={setQuoted}
            autoApply={autoApply}
            onToggleAutoApply={toggleAutoApply}
            statusState={statusState}
          />
        </div>
        <div className="flex min-h-0 max-w-md flex-[35] flex-col border-l border-line">
          {originalRequest && (
            <div className="shrink-0 border-b border-line">
              <button
                type="button"
                onClick={() => setShowOriginalRequest((v) => !v)}
                className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-[11px] font-medium text-ink-muted transition hover:text-ink"
              >
                <MessageSquareText className="h-3.5 w-3.5 shrink-0" />
                <span className="flex-1">Original request</span>
                {showOriginalRequest ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </button>
              {showOriginalRequest && (
                <p className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words border-t border-line px-3 py-2 text-[12px] text-ink-soft">
                  {originalRequest}
                </p>
              )}
            </div>
          )}
          <div className="min-h-0 flex-1">
            {conversationId && (
              <ChatPanel
                key={conversationId}
                conversationId={conversationId}
                accessToken={accessToken}
                initialMessages={initialMessages}
                prefillText={quoted}
                onPrefillConsumed={() => setQuoted(null)}
                emptyStateTitle="Ask about this prompt"
                emptyStateDescription="Ask questions or refine details — highlight text in the canvas to quote it here."
                onApplyCanvasEdit={handleApplyCanvasEdit}
                autoApplyCanvasEdits={autoApply}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
