"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  listChatConversations,
  listProjects,
  type ChatConversation,
  type ChatConversationDetail,
  type ChatMode,
  type Project,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

const PROJECT_STORAGE_KEY = "prism_chat_project_id";

export default function ChatPage() {
  const accessToken = getStoredSession()?.accessToken ?? null;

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

  useEffect(() => {
    if (!accessToken) {
      setProjectsLoading(false);
      return;
    }
    listProjects(accessToken)
      .then((list) => {
        setProjects(list);
        const stored = typeof window !== "undefined" ? localStorage.getItem(PROJECT_STORAGE_KEY) : null;
        const fallback = stored && list.some((p) => p.id === stored) ? stored : list[0]?.id ?? null;
        setProjectId(fallback);
      })
      .catch((err) => setError(formatApiError(err, "Failed to load projects")))
      .finally(() => setProjectsLoading(false));
  }, [accessToken]);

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
    } else {
      setActiveConversation(null);
    }
  }, [loadConversations]);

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

  // Creates the conversation lazily, together with its first message — a
  // fresh chat has no DB row until the user actually sends something.
  const startConversationWithDraft = useCallback(
    async (draft: string) => {
      if (!accessToken || !projectId) return;
      try {
        const conversation = await createChatConversation(accessToken, {
          project_id: projectId,
          mode: "chat",
        });
        // Only the effect-retriggering mode switch (enhance -> chat) can race
        // with the reset below; skip exactly one reset in that case.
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
      <div className="p-8">
        <EmptyState icon={MessageCircle} title="Sign in required" description="Sign in again to use Chat." />
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      {/* Top bar — mode switch, centered */}
      <div className="relative flex shrink-0 items-center justify-center border-b border-line px-4 py-3">
        <div className="flex items-center gap-2 rounded-xl border border-line bg-surface p-1 shadow-card">
          <button
            type="button"
            onClick={() => setMode("chat")}
            className={cn(
              "rounded-lg px-3.5 py-1.5 text-[12.5px] font-medium transition",
              mode === "chat" ? "bg-brand text-white shadow-btn" : "text-ink-muted hover:text-ink",
            )}
          >
            Chat
          </button>
          <button
            type="button"
            onClick={() => setMode("enhance")}
            className={cn(
              "rounded-lg px-3.5 py-1.5 text-[12.5px] font-medium transition",
              mode === "enhance" ? "bg-brand text-white shadow-btn" : "text-ink-muted hover:text-ink",
            )}
          >
            Enhance prompt
          </button>
        </div>
      </div>

      {error && (
        <div className="mx-4 mt-3 shrink-0 rounded-xl border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-700">
          {error}
        </div>
      )}

      {projectsLoading ? (
        <div className="p-6">
          <LoadingState />
        </div>
      ) : !projectId ? (
        <div className="p-6">
          <EmptyState
            icon={MessageCircle}
            title="No projects yet"
            description="Index a project first — Chat needs a project to search against."
          />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1">
          {/* Secondary sidebar — project picker + conversation history */}
          <aside className="flex w-[260px] shrink-0 flex-col border-r border-line bg-elevated/20">
            <div className="shrink-0 border-b border-line p-3">
              <select
                value={projectId}
                onChange={(e) => handleSelectProject(e.target.value)}
                className="h-9 w-full rounded-xl border border-line bg-surface px-2.5 text-[12.5px] text-ink-soft focus:outline-none"
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="shrink-0 p-3 pb-2">
              <button
                type="button"
                onClick={handleNewClick}
                className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-line bg-surface px-3 py-2 text-[12.5px] font-medium text-ink-soft shadow-card transition hover:bg-elevated hover:text-ink"
              >
                <MessageCirclePlus className="h-4 w-4" />
                New {mode === "chat" ? "chat" : "enhanced prompt"}
              </button>
            </div>

            <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3">
              {conversationsLoading ? (
                <div className="skeleton h-16 rounded-xl" />
              ) : conversations.length === 0 ? (
                <p className="px-2 py-6 text-center text-[12px] text-ink-muted">
                  No {mode === "chat" ? "conversations" : "enhanced prompts"} yet.
                </p>
              ) : (
                conversations.map((c) => (
                  <div
                    key={c.id}
                    className={cn(
                      "group flex items-center gap-1 rounded-xl px-2.5 py-2 text-left",
                      activeConversation?.id === c.id ? "bg-elevated" : "hover:bg-elevated/60",
                    )}
                  >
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
                      className="shrink-0 rounded-lg p-1 text-ink-faint opacity-0 transition hover:bg-red-500/10 hover:text-red-600 group-hover:opacity-100"
                      aria-label="Delete conversation"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))
              )}
            </div>
          </aside>

          {/* Chat / enhance surface — takes remaining space */}
          <div className="min-h-0 flex-1">
            {mode === "enhance" ? (
              activeLoading ? (
                <LoadingState />
              ) : (
                <EnhancePanel
                  key={activeConversation?.id ?? enhanceResetKey}
                  accessToken={accessToken}
                  projectId={projectId}
                  projectName={activeProjectName}
                  initialConversation={activeConversation}
                  onEnhanced={() => void loadConversations()}
                />
              )
            ) : activeLoading ? (
              <LoadingState />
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
