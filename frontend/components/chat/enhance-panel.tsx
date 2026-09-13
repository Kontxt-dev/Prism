"use client";

import { ChevronDown, ChevronUp, MessageSquareText, Telescope } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChatPanel } from "@/components/chat/chat-panel";
import { CanvasPane, type CanvasPaneHandle } from "@/components/chat/canvas-pane";
import { NewChatComposer, TARGET_AGENT_OPTIONS, type TargetAgent } from "@/components/chat/new-chat-composer";
import { ResearchTrace, type ActivityItem } from "@/components/chat/research-trace";
import type {
  GrepFileToolPart,
  ReadFileToolPart,
  SearchToolPart,
  WorkItemToolPart,
} from "@/components/chat/tool-cards";
import {
  chatApiUrl,
  createChatConversation,
  formatApiError,
  getApiBaseUrl,
  listCanvasRevisions,
  restoreCanvasRevision,
  updateCanvasContent,
  type CanvasRevision,
  type ChatConversationDetail,
} from "@/lib/api";
import { parseAiSdkStream } from "@/lib/ai-sdk-stream";

type Phase = "idle" | "generating" | "ready";

const AUTO_APPLY_STORAGE_KEY = "prism_enhance_auto_apply";
const TARGET_AGENT_STORAGE_KEY = "prism_enhance_target_agent";

export function EnhancePanel({
  accessToken,
  projectId,
  projectName,
  initialConversation,
  onEnhanced,
  onTitleUpdate,
  autogen = false,
}: {
  accessToken: string;
  projectId: string;
  projectName?: string;
  initialConversation?: ChatConversationDetail | null;
  onEnhanced?: () => void;
  onTitleUpdate?: (conversationId: string, title: string) => void;
  autogen?: boolean;
}) {
  const [conversationId, setConversationId] = useState<string | null>(
    initialConversation?.id ?? null,
  );
  const [canvasText, setCanvasText] = useState(initialConversation?.canvas_content ?? "");
  const [phase, setPhase] = useState<Phase>(initialConversation?.canvas_content ? "ready" : "idle");
  const [error, setError] = useState<string | null>(null);
  const [quoted, setQuoted] = useState<string | null>(null);
  const [statusState, setStatusState] = useState<string | null>(null);
  const [sourcesFound, setSourcesFound] = useState<number | null>(null);
  const [activityOrder, setActivityOrder] = useState<ActivityItem[]>([]);
  const [toolParts, setToolParts] = useState<Record<string, SearchToolPart | ReadFileToolPart | GrepFileToolPart | WorkItemToolPart>>(
    {},
  );
  const [reasoningBursts, setReasoningBursts] = useState<Record<string, string>>({});
  const [activeReasoningKey, setActiveReasoningKey] = useState<string | null>(null);
  const [researchOpen, setResearchOpen] = useState(true);
  const [autoApply, setAutoApply] = useState(false);
  const [originalRequest, setOriginalRequest] = useState<string | null>(
    initialConversation?.messages?.[0]?.content ?? null,
  );
  const [showOriginalRequest, setShowOriginalRequest] = useState(false);
  const [targetAgent, setTargetAgent] = useState<TargetAgent>("generic");
  const [revisions, setRevisions] = useState<CanvasRevision[]>([]);
  const [revisionsLoading, setRevisionsLoading] = useState(false);
  const canvasRef = useRef<CanvasPaneHandle>(null);
  const draftInputRef = useRef<HTMLTextAreaElement>(null);
  const autogenStarted = useRef(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    setAutoApply(window.localStorage.getItem(AUTO_APPLY_STORAGE_KEY) === "1");
    const savedAgent = window.localStorage.getItem(TARGET_AGENT_STORAGE_KEY);
    if (savedAgent && TARGET_AGENT_OPTIONS.some((o) => o.value === savedAgent)) {
      setTargetAgent(savedAgent as TargetAgent);
    }
  }, []);

  const handleTargetAgentChange = (agent: TargetAgent) => {
    setTargetAgent(agent);
    if (typeof window !== "undefined") {
      window.localStorage.setItem(TARGET_AGENT_STORAGE_KEY, agent);
    }
  };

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

  useEffect(() => {
    if (phase !== "ready" || activityOrder.length === 0) return;
    const timer = setTimeout(() => setResearchOpen(false), 1200);
    return () => clearTimeout(timer);
  }, [phase, activityOrder.length]);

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
      setRevisions([]);
      setSourcesFound(null);
      setActivityOrder([]);
      setToolParts({});
      setReasoningBursts({});
      setActiveReasoningKey(null);
      setResearchOpen(true);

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
          body: JSON.stringify({ draft_text: draftText, target_agent: targetAgent }),
        });

        let accumulated = "";
        let order: ActivityItem[] = [];
        const tools: Record<string, SearchToolPart | ReadFileToolPart | GrepFileToolPart | WorkItemToolPart> = {};
        const bursts: Record<string, string> = {};
        let burstCounter = 0;
        let openBurstKey: string | null = null;
        let streamError: string | null = null;
        await parseAiSdkStream(res, {
          onTextDelta: (delta) => {
            accumulated += delta;
            setCanvasText(accumulated);
          },
          onReasoningStart: () => {
            burstCounter += 1;
            openBurstKey = `reasoning-${burstCounter}`;
            bursts[openBurstKey] = "";
            order = [...order, { kind: "reasoning", key: openBurstKey }];
            setActiveReasoningKey(openBurstKey);
            setActivityOrder(order);
          },
          onReasoningDelta: (delta) => {
            if (!openBurstKey) return;
            bursts[openBurstKey] = (bursts[openBurstKey] ?? "") + delta;
            setReasoningBursts({ ...bursts });
          },
          onReasoningEnd: () => {
            openBurstKey = null;
            setActiveReasoningKey(null);
          },
          onToolInputStart: ({ toolCallId, toolName }) => {
            tools[toolCallId] = {
              type: "dynamic-tool",
              toolName,
              toolCallId,
              state: "input-streaming",
            } as SearchToolPart;
            order = [...order, { kind: "tool", key: toolCallId }];
            setActivityOrder(order);
            setToolParts({ ...tools });
          },
          onToolInputAvailable: ({ toolCallId, toolName, input }) => {
            const prev = tools[toolCallId];
            tools[toolCallId] = {
              ...(prev ?? {}),
              type: "dynamic-tool",
              toolName,
              toolCallId,
              state: "input-available",
              input,
            } as SearchToolPart;
            setToolParts({ ...tools });
          },
          onToolOutputAvailable: ({ toolCallId, output }) => {
            const prev = tools[toolCallId];
            if (!prev) return;
            tools[toolCallId] = { ...prev, state: "output-available", output } as SearchToolPart;
            setToolParts({ ...tools });
          },
          onToolOutputError: ({ toolCallId, errorText }) => {
            const prev = tools[toolCallId];
            if (!prev) return;
            tools[toolCallId] = { ...prev, state: "output-error", errorText } as SearchToolPart;
            setToolParts({ ...tools });
          },
          onStatus: (state, data) => {
            setStatusState(state);
            if (state === "grounding" && typeof data?.sources === "number") {
              setSourcesFound(data.sources);
            }
          },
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
    [accessToken, projectId, conversationId, onEnhanced, onTitleUpdate, targetAgent],
  );

  useEffect(() => {
    if (!autogen || autogenStarted.current) return;
    if (initialConversation?.canvas_content) return;
    const draft = initialConversation?.messages?.[0]?.content;
    if (!draft) return;
    autogenStarted.current = true;
    void generate(draft);
  }, [autogen, generate, initialConversation]);

  const handleSaveCanvas = useCallback(
    (content: string, opts?: { checkpoint?: boolean; label?: string }) => {
      setCanvasText(content);
      if (!conversationId) return;
      void updateCanvasContent(accessToken, conversationId, content, opts).catch(() => {});
    },
    [accessToken, conversationId],
  );

  const handleRequestRevisions = useCallback(async () => {
    if (!conversationId) return;
    setRevisionsLoading(true);
    try {
      const list = await listCanvasRevisions(accessToken, conversationId);
      setRevisions(list);
    } catch {
      // Leave the previous list in place; the dropdown just shows what it has.
    } finally {
      setRevisionsLoading(false);
    }
  }, [accessToken, conversationId]);

  const handleRestoreRevision = useCallback(
    async (revisionId: string) => {
      if (!conversationId) return;
      try {
        const conversation = await restoreCanvasRevision(accessToken, conversationId, revisionId);
        const restored = conversation.canvas_content ?? "";
        setCanvasText(restored);
        canvasRef.current?.setContent(restored);
        const list = await listCanvasRevisions(accessToken, conversationId);
        setRevisions(list);
      } catch (err) {
        setError(formatApiError(err, "Failed to restore that version"));
      }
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
        targetAgent={targetAgent}
        onTargetAgentChange={handleTargetAgentChange}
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
              sourcesFound={sourcesFound}
              revisions={revisions}
              revisionsLoading={revisionsLoading}
              onRequestRevisions={handleRequestRevisions}
              onRestoreRevision={handleRestoreRevision}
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
          {activityOrder.length > 0 && (() => {
            const stepCount = activityOrder.filter((i) => i.kind === "tool").length;
            return (
              <div className="shrink-0 border-b border-line">
                <button
                  type="button"
                  onClick={() => setResearchOpen((v) => !v)}
                  className="flex w-full items-center gap-2.5 px-3.5 py-3 text-left transition hover:bg-elevated/40"
                >
                  <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-brand/10 text-brand">
                    <Telescope className="h-4 w-4" />
                  </span>
                  <span className="flex-1">
                    <span className="text-[12.5px] font-medium text-ink">Research</span>
                    <span className="ml-1.5 text-[11.5px] text-ink-faint">
                      {phase === "generating"
                        ? "in progress…"
                        : `${stepCount} step${stepCount === 1 ? "" : "s"} taken`}
                    </span>
                  </span>
                  {researchOpen ? (
                    <ChevronUp className="h-4 w-4 shrink-0 text-ink-muted" />
                  ) : (
                    <ChevronDown className="h-4 w-4 shrink-0 text-ink-muted" />
                  )}
                </button>
                {researchOpen && (
                  <div className="max-h-[28rem] overflow-y-auto border-t border-line bg-elevated/20 px-3.5 py-3.5">
                    <ResearchTrace
                      order={activityOrder}
                      toolParts={toolParts}
                      reasoningBursts={reasoningBursts}
                      activeReasoningKey={activeReasoningKey}
                    />
                  </div>
                )}
              </div>
            );
          })()}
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
