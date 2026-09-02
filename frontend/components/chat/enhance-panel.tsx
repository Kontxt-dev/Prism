"use client";

import { ChevronDown, ChevronUp, MessageSquareText } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChatPanel } from "@/components/chat/chat-panel";
import { CanvasPane, type CanvasPaneHandle } from "@/components/chat/canvas-pane";
import { NewChatComposer } from "@/components/chat/new-chat-composer";
import { PlanningQuestions } from "@/components/chat/planning-questions";
import {
  answerPlanning,
  chatApiUrl,
  createChatConversation,
  formatApiError,
  getApiBaseUrl,
  updateCanvasContent,
  type ChatConversationDetail,
} from "@/lib/api";
import {
  parseAiSdkStream,
  type PlanningInference,
  type PlanningQuestion,
} from "@/lib/ai-sdk-stream";

type Phase = "idle" | "generating" | "questioning" | "ready" | "failed";

const AUTO_APPLY_STORAGE_KEY = "prism_enhance_auto_apply";
const REGENERATE = "regenerate";

const PROGRESS_STEPS = [
  { key: "understanding request", label: "Understanding" },
  { key: "searching codebase", label: "Searching" },
  { key: "reasoning about architecture", label: "Reasoning" },
  { key: "verifying change set", label: "Verifying" },
  { key: "composing prompt", label: "Composing" },
] as const;

function progressStepIndex(status: string | null): number {
  if (!status) return -1;
  const lower = status.toLowerCase();
  for (let i = 0; i < PROGRESS_STEPS.length; i += 1) {
    if (lower.includes(PROGRESS_STEPS[i].key.split(" ")[0]!)) return i;
    if (lower === PROGRESS_STEPS[i].key) return i;
  }
  if (lower.includes("understand")) return 0;
  if (lower.includes("search")) return 1;
  if (lower.includes("reason")) return 2;
  if (lower.includes("verif")) return 3;
  if (lower.includes("compos")) return 4;
  if (lower.includes("locat")) return 2;
  return -1;
}

function initialPhase(conv?: ChatConversationDetail | null): Phase {
  if (conv?.planning_status === "questioning") return "questioning";
  if (conv?.canvas_content) return "ready";
  return "idle";
}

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
  const [phase, setPhase] = useState<Phase>(initialPhase(initialConversation));
  const [error, setError] = useState<string | null>(null);
  const [quoted, setQuoted] = useState<string | null>(null);
  const [statusState, setStatusState] = useState<string | null>(null);
  const [autoApply, setAutoApply] = useState(false);
  const [originalRequest, setOriginalRequest] = useState<string | null>(
    initialConversation?.messages?.[0]?.content ?? null,
  );
  const [showOriginalRequest, setShowOriginalRequest] = useState(false);
  const [questions, setQuestions] = useState<PlanningQuestion[]>(
    (initialConversation?.pending_questions as PlanningQuestion[]) ?? [],
  );
  const [questionRound, setQuestionRound] = useState(initialConversation?.round ?? 0);
  const [inferences, setInferences] = useState<PlanningInference[]>(
    (initialConversation?.shown_inferences as PlanningInference[]) ?? [],
  );
  const [submitting, setSubmitting] = useState(false);
  const [changeSetPreview, setChangeSetPreview] = useState<Record<string, unknown> | null>(null);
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

  const consumeStream = useCallback(
    async (res: Response, convId: string) => {
      let accumulated = "";
      let streamError: string | null = null;
      let sawQuestions = false;
      await parseAiSdkStream(res, {
        onTextDelta: (delta) => {
          accumulated += delta;
          setCanvasText(accumulated);
        },
        onStatus: (state) => setStatusState(state),
        onPlanning: (data) => {
          if (data.change_set_counts && typeof data.change_set_counts === "object") {
            setChangeSetPreview(data.change_set_counts as Record<string, unknown>);
          }
        },
        onTitle: (title) => onTitleUpdate?.(convId, title),
        onQuestions: ({ round, questions: qs }) => {
          sawQuestions = true;
          setQuestionRound(round);
          setQuestions(qs);
          setPhase("questioning");
        },
        onInferences: (inf) => setInferences(inf),
        onError: (message) => {
          streamError = message;
        },
      });
      if (streamError) {
        setPhase("failed");
        setError(streamError);
        return;
      }
      if (!sawQuestions) {
        setPhase("ready");
        onEnhanced?.();
      }
    },
    [onEnhanced, onTitleUpdate],
  );

  const generate = useCallback(
    async (draftText: string) => {
      setError(null);
      setStatusState("understanding codebase");
      setPhase("generating");
      setCanvasText("");
      setOriginalRequest(draftText);
      setShowOriginalRequest(false);
      setQuestions([]);
      setInferences([]);
      setChangeSetPreview(null);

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

        await consumeStream(res, convId);
      } catch (err) {
        setError(formatApiError(err, "Failed to generate the prompt"));
        setPhase("idle");
      } finally {
        setStatusState(null);
      }
    },
    [accessToken, projectId, conversationId, consumeStream],
  );

  const submitAnswers = useCallback(
    async (answers: Record<string, string[]>) => {
      if (!conversationId) return;
      setError(null);
      setPhase("generating");
      setStatusState("searching codebase");
      setSubmitting(true);
      try {
        const res = await answerPlanning(accessToken, conversationId, {
          round: questionRound,
          answers,
        });
        await consumeStream(res, conversationId);
      } catch (err) {
        setError(formatApiError(err, "Failed to continue planning"));
        setPhase("questioning");
      } finally {
        setSubmitting(false);
        setStatusState(null);
      }
    },
    [accessToken, conversationId, questionRound, consumeStream],
  );

  const handleSaveCanvas = useCallback(
    (content: string) => {
      setCanvasText(content);
      if (!conversationId) return;
      void updateCanvasContent(accessToken, conversationId, content).catch(() => {});
    },
    [accessToken, conversationId],
  );

  const activeStep = progressStepIndex(statusState);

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
          {phase === "failed" && (
            <button
              type="button"
              className="ml-2 underline"
              onClick={() => {
                setPhase("idle");
                setError(null);
              }}
            >
              Try again
            </button>
          )}
        </div>
      )}

      {phase === "generating" && statusState && (
        <div className="mx-4 mt-3 shrink-0 rounded-lg border border-line bg-elevated/40 px-3 py-2">
          <div className="mb-2 flex items-center gap-2 text-[11px] text-ink-muted">
            {PROGRESS_STEPS.map((step, idx) => (
              <span
                key={step.key}
                className={
                  idx <= activeStep
                    ? "font-medium text-brand"
                    : idx === activeStep + 1
                      ? "text-ink-soft"
                      : "text-ink-muted/60"
                }
              >
                {step.label}
                {idx < PROGRESS_STEPS.length - 1 ? " →" : ""}
              </span>
            ))}
          </div>
          {changeSetPreview && (
            <p className="text-[11px] text-ink-soft">
              Change set:{" "}
              {Object.entries(changeSetPreview)
                .map(([k, v]) => `${k}=${String(v)}`)
                .join(" · ")}
            </p>
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="min-h-0 min-w-0 flex-[65] p-4">
          <div className="h-full overflow-hidden rounded-xl border border-line bg-elevated/30 shadow-card">
            {phase === "questioning" ? (
              <div className="flex h-full items-center justify-center p-6 text-center text-[13px] text-ink-muted">
                Waiting for your decision — choose an option on the right.
              </div>
            ) : (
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
            )}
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
            {phase === "questioning" ? (
              <PlanningQuestions
                questions={questions}
                inferences={inferences}
                submitting={submitting}
                questionRound={questionRound}
                onSubmit={(answers) => void submitAnswers(answers)}
              />
            ) : (
              conversationId && (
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
              )
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
