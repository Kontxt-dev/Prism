"use client";

import { ChevronDown, ChevronUp, MessageSquareText } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChatPanel } from "@/components/chat/chat-panel";
import { CanvasPane, type CanvasPaneHandle } from "@/components/chat/canvas-pane";
import { NewChatComposer } from "@/components/chat/new-chat-composer";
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
  onTitleUpdate,
}: {
  accessToken: string;
  projectId: string;
  projectName?: string;
  initialConversation?: ChatConversationDetail | null;
  onEnhanced?: () => void;
  onTitleUpdate?: (conversationId: string, title: string) => void;
}) {
  const [conversationId, setConversationId] = useState<string | null>(
    initialConversation?.id ?? null,
  );
  const [canvasText, setCanvasText] = useState(initialConversation?.canvas_content ?? "");
  const [phase, setPhase] = useState<Phase>(initialConversation?.canvas_content ? "ready" : "idle");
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
          onTitle: (title) => onTitleUpdate?.(convId, title),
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
    [accessToken, projectId, conversationId, onEnhanced, onTitleUpdate],
  );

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
      <NewChatComposer
        variant="enhance"
        projectName={projectName}
        error={error}
        textareaRef={draftInputRef}
        onStart={(text) => void generate(text)}
      />
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface">
      {error && (
        <div className="mx-4 mt-3 shrink-0 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
          {error}
        </div>
      )}

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="min-h-0 min-w-0 flex-[65] p-4">
          <div className="h-full overflow-hidden rounded-xl border border-line bg-elevated/30 shadow-card">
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
        </div>
        <div className="flex min-h-0 max-w-md flex-[35] flex-col overflow-hidden border-l border-line bg-surface">
          {originalRequest && (
            <div className="shrink-0 border-b border-line">
              <button
                type="button"
                onClick={() => setShowOriginalRequest((v) => !v)}
                className="flex w-full items-center gap-1.5 px-3 py-2.5 text-left text-[11px] font-medium text-ink-muted transition hover:text-ink"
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
                <p className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words border-t border-line px-3 py-2.5 text-[12px] leading-relaxed text-ink-soft">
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
