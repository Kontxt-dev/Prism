"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { MessageCirclePlus, MessageCircle, Trash2 } from "lucide-react";
import { EmptyState, LoadingState } from "@/components/app/app-shell";
import { ChatPanel } from "@/components/chat/chat-panel";
import { EnhancePanel } from "@/components/chat/enhance-panel";
import { NewChatComposer } from "@/components/chat/new-chat-composer";
import {
  createChatConversation,
  deleteChatConversation,
  formatApiError,
  getChatConversation,
  getOverlayStatus,
  listChatConversations,
  listProjects,
  type ChatConversation,
  type ChatConversationDetail,
  type ChatMode,
  type OverlayStatus,
  type Project,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";
import { useAuth } from "@/components/providers/auth-provider";

const PROJECT_STORAGE_KEY = "prism_chat_project_id";

export default function ChatPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <ChatPageInner />
    </Suspense>
  );
}

function ChatPageInner() {
  const { user } = useAuth();
  const accessToken = getStoredSession()?.accessToken ?? null;
  const searchParams = useSearchParams();
  const [autogen, setAutogen] = useState(false);
  const [evalReply, setEvalReply] = useState(false);
  const [evalReplyFor, setEvalReplyFor] = useState<string | null>(null);
  const consumedEvalReplyFor = useRef<string | null>(null);

  const [mode, setMode] = useState<ChatMode>("chat");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [projectsLoading, setProjectsLoading] = useState(true);

  const [conversations, setConversations] = useState<ChatConversation[]>([]);
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const [activeConversation, setActiveConversation] = useState<ChatConversationDetail | null>(null);
  const [activeLoading, setActiveLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingDraft, setPendingDraft] = useState<string | null>(null);
  const [enhanceResetKey, setEnhanceResetKey] = useState(0);
  const [overlayStatus, setOverlayStatus] = useState<OverlayStatus | null>(null);

  useEffect(() => {
    if (!accessToken || !projectId) {
      setOverlayStatus(null);
      return;
    }
    getOverlayStatus(accessToken, projectId)
      .then(setOverlayStatus)
      .catch(() => setOverlayStatus(null));
  }, [accessToken, projectId]);

  useEffect(() => {
    if (!accessToken) {
      setProjectsLoading(false);
      return;
    }
    listProjects(accessToken)
      .then((list) => {
        setProjects(list);
        const qProject = searchParams.get("project");
        const stored = typeof window !== "undefined" ? localStorage.getItem(PROJECT_STORAGE_KEY) : null;
        const fromQuery = qProject && list.some((p) => p.id === qProject) ? qProject : null;
        const fallback = fromQuery ?? (stored && list.some((p) => p.id === stored) ? stored : list[0]?.id ?? null);
        if (fromQuery && typeof window !== "undefined") {
          localStorage.setItem(PROJECT_STORAGE_KEY, fromQuery);
        }
        setProjectId(fallback);
      })
      .catch((err) => setError(formatApiError(err, "Failed to load projects")))
      .finally(() => setProjectsLoading(false));
  }, [accessToken, searchParams]);

  const applyConversationTitle = useCallback((conversationId: string, title: string) => {
    setConversations((prev) =>
      prev.map((c) => (c.id === conversationId && c.title !== title ? { ...c, title } : c)),
    );
    setActiveConversation((prev) =>
      prev && prev.id === conversationId && prev.title !== title ? { ...prev, title } : prev,
    );
  }, []);

  const loadConversations = useCallback(async () => {
    if (!accessToken || !projectId) return;
    setConversationsLoading(true);
    try {
      const list = await listChatConversations(accessToken, { project_id: projectId, mode });
      setConversations(list);
    } catch (err) {
      setError(formatApiError(err, "Failed to load conversations"));
    } finally {
      setConversationsLoading(false);
    }
  }, [accessToken, projectId, mode]);

  const skipNextResetRef = useRef(false);

  useEffect(() => {
    void loadConversations();
    if (skipNextResetRef.current) {
      skipNextResetRef.current = false;
      return;
    }
    if (searchParams.get("conversation")) {
      return;
    }
    setActiveConversation(null);
  }, [loadConversations, searchParams]);

  const openConversation = useCallback(
    async (id: string) => {
      if (!accessToken) return;
      setActiveLoading(true);
      try {
        const detail = await getChatConversation(accessToken, id);
        setActiveConversation(detail);
      } catch (err) {
        setError(formatApiError(err, "Failed to load conversation"));
      } finally {
        setActiveLoading(false);
      }
    },
    [accessToken],
  );

  useEffect(() => {
    const qMode = searchParams.get("mode");
    const qConv = searchParams.get("conversation");
    const qAutogen = searchParams.get("autogen");
    const qEvalReply = searchParams.get("eval_reply");
    if (qMode === "chat" || qMode === "enhance") {
      skipNextResetRef.current = true;
      setMode(qMode);
    }
    if (qAutogen === "1") setAutogen(true);
    if (qEvalReply === "1" && qConv && consumedEvalReplyFor.current !== qConv) {
      setEvalReply(true);
      setEvalReplyFor(qConv);
    }
    if (qConv && accessToken) {
      skipNextResetRef.current = true;
      void openConversation(qConv);
    }
  }, [searchParams, accessToken, openConversation]);

  const startConversationWithDraft = useCallback(
    async (draft: string) => {
      if (!accessToken || !projectId) return;
      try {
        const conversation = await createChatConversation(accessToken, {
          project_id: projectId,
          mode: "chat",
        });
        if (mode !== "chat") skipNextResetRef.current = true;
        setMode("chat");
        setActiveConversation({ ...conversation, messages: [] });
        setPendingDraft(draft);
        void loadConversations();
      } catch (err) {
        setError(formatApiError(err, "Failed to create conversation"));
      }
    },
    [accessToken, projectId, mode, loadConversations],
  );

  const handleNewClick = useCallback(() => {
    if (mode === "enhance") {
      setActiveConversation(null);
      setEnhanceResetKey((k) => k + 1);
      return;
    }
    setActiveConversation(null);
    setPendingDraft(null);
  }, [mode]);

  const handleDeleteConversation = useCallback(
    async (id: string) => {
      if (!accessToken) return;
      try {
        await deleteChatConversation(accessToken, id);
        if (activeConversation?.id === id) setActiveConversation(null);
        void loadConversations();
      } catch (err) {
        setError(formatApiError(err, "Failed to delete conversation"));
      }
    },
    [accessToken, activeConversation, loadConversations],
  );

  const handleSelectProject = (id: string) => {
    setProjectId(id);
    if (typeof window !== "undefined") localStorage.setItem(PROJECT_STORAGE_KEY, id);
    setActiveConversation(null);
  };

  const activeProjectName = useMemo(
    () => projects.find((p) => p.id === projectId)?.name ?? "",
    [projects, projectId],
  );

  if (!accessToken) {
    return (
      <div className="flex h-full items-center justify-center p-8">
        <EmptyState icon={MessageCircle} title="Sign in required" description="Sign in again to use Chat." />
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-surface">
      <div className="flex shrink-0 items-center justify-center border-b border-line bg-surface px-4 py-2.5">
        <div
          className="tab-list shadow-card"
          data-cols="2"
          style={{ ["--tab-i" as string]: mode === "chat" ? 0 : 1 }}
        >
          <span className="tab-pill" aria-hidden />
          {(["chat", "enhance"] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setMode(m)}
              className={cn("tab-trigger min-w-[7.5rem]", mode === m && "tab-trigger-active")}
            >
              {m === "chat" ? "Chat" : "Enhance prompt"}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="mx-4 mt-3 shrink-0 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">
          {error}
        </div>
      )}

      {projectsLoading ? (
        <div className="flex min-h-0 flex-1 items-center justify-center p-6">
          <LoadingState />
        </div>
      ) : !projectId ? (
        <div className="flex min-h-0 flex-1 items-center justify-center p-6">
          <EmptyState
            icon={MessageCircle}
            title="No projects yet"
            description="Index a project first — Chat needs a project to search against."
          />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <aside className="flex w-[248px] shrink-0 flex-col border-r border-line bg-elevated/40">
            <div className="shrink-0 space-y-2 border-b border-line p-3">
              <p className="px-0.5 text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
                Project
              </p>
              <select
                value={projectId}
                onChange={(e) => handleSelectProject(e.target.value)}
                className="premium-input h-9 text-[12.5px]"
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
              {user?.team &&
                overlayStatus &&
                overlayStatus.status !== "idle" &&
                overlayStatus.status !== "failed" && (
                <p className="px-0.5 text-[11px] font-medium text-brand">Main + your local index</p>
              )}
              <button
                type="button"
                onClick={handleNewClick}
                className="ix-press flex w-full items-center justify-center gap-1.5 rounded-lg bg-brand px-3 py-2 text-[12.5px] font-medium text-white shadow-btn transition hover:bg-brand-hover"
              >
                <MessageCirclePlus className="h-4 w-4" />
                New {mode === "chat" ? "chat" : "enhanced prompt"}
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto px-2 py-3">
              <p className="mb-2 px-2 text-[11px] font-medium uppercase tracking-[0.08em] text-ink-faint">
                {mode === "chat" ? "Conversations" : "Enhanced prompts"}
              </p>
              {conversationsLoading ? (
                <div className="space-y-1.5 px-1">
                  <div className="skeleton h-10 rounded-lg" />
                  <div className="skeleton h-10 rounded-lg" />
                  <div className="skeleton h-10 rounded-lg" />
                </div>
              ) : conversations.length === 0 ? (
                <p className="px-2 py-8 text-center text-[12px] leading-relaxed text-ink-muted">
                  Nothing here yet. Start with a new {mode === "chat" ? "chat" : "prompt"}.
                </p>
              ) : (
                <div className="space-y-0.5">
                  {conversations.map((c) => {
                    const isActive = activeConversation?.id === c.id;
                    return (
                      <div
                        key={c.id}
                        className={cn(
                          "group relative flex items-center gap-1 rounded-lg px-2.5 py-2 text-left transition-colors cv-auto",
                          isActive
                            ? "bg-surface text-ink shadow-card"
                            : "hover:bg-surface/70",
                        )}
                      >
                        {isActive && (
                          <span className="absolute left-0 top-1/2 h-4 w-[2px] -translate-y-1/2 rounded-full bg-brand" />
                        )}
                        <button
                          type="button"
                          onClick={() => void openConversation(c.id)}
                          className="min-w-0 flex-1 truncate text-left text-[12.5px] text-ink-soft"
                          title={c.title ?? "Untitled"}
                        >
                          {c.title || "Untitled"}
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDeleteConversation(c.id)}
                          className="shrink-0 rounded-md p-1 text-ink-faint opacity-0 transition hover:bg-red-500/10 hover:text-red-600 group-hover:opacity-100"
                          aria-label="Delete conversation"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </aside>

          <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-surface">
            {mode === "enhance" ? (
              activeLoading ? (
                <div className="flex h-full items-center justify-center">
                  <LoadingState />
                </div>
              ) : (
                <EnhancePanel
                  key={activeConversation?.id ?? enhanceResetKey}
                  accessToken={accessToken}
                  projectId={projectId}
                  projectName={activeProjectName}
                  initialConversation={activeConversation}
                  onEnhanced={() => void loadConversations()}
                  onTitleUpdate={applyConversationTitle}
                  autogen={autogen}
                />
              )
            ) : activeLoading ? (
              <div className="flex h-full items-center justify-center">
                <LoadingState />
              </div>
            ) : activeConversation ? (
              <ChatPanel
                key={activeConversation.id}
                conversationId={activeConversation.id}
                accessToken={accessToken}
                initialMessages={activeConversation.messages}
                pinnedWorkKeys={activeConversation.pinned_work_keys}
                initialDraft={pendingDraft}
                onDraftConsumed={() => setPendingDraft(null)}
                onFirstMessage={() => void loadConversations()}
                onTitleUpdate={(title) => applyConversationTitle(activeConversation.id, title)}
                evalReply={Boolean(evalReply && evalReplyFor && activeConversation.id === evalReplyFor)}
                onEvalReplyConsumed={() => {
                  if (evalReplyFor) consumedEvalReplyFor.current = evalReplyFor;
                  setEvalReply(false);
                  setEvalReplyFor(null);
                }}
              />
            ) : (
              <NewChatComposer
                projectName={activeProjectName}
                onStart={(text) => void startConversationWithDraft(text)}
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
