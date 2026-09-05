"use client";

import { autoUpdate, flip, offset, shift, useFloating } from "@floating-ui/react";
import {
  Bold,
  Check,
  Code,
  Copy,
  Download,
  Eye,
  Heading2,
  History,
  Italic,
  List,
  MessageSquarePlus,
  Pencil,
  RotateCcw,
  Zap,
} from "lucide-react";
import { AnimatePresence, motion } from "framer-motion";
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { MessageResponse } from "@/components/ai-elements/message";
import { CanvasStreamingHero } from "@/components/chat/streaming-status";
import { cn } from "@/lib/utils";
import type { CanvasRevision } from "@/lib/api";

const SAVE_DEBOUNCE_MS = 600;

export interface CanvasPaneHandle {
  /**
   * Applies a batch of find/replace edits to the live DOM, all-or-nothing: if any
   * `find` isn't currently present (canvas changed since the edits were proposed),
   * nothing is applied and this returns false.
   */
  applyEdits: (edits: { find: string; replace: string }[]) => boolean;
  /** Replaces the whole DOM content, e.g. after restoring a revision. Does not call onSave. */
  setContent: (text: string) => void;
}

function ToolbarButton({
  label,
  onClick,
  active,
  children,
}: {
  label: string;
  onClick: () => void;
  active?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onMouseDown={(e) => e.preventDefault()}
      onClick={onClick}
      className={cn(
        "flex h-7 w-7 items-center justify-center rounded-md text-ink-muted transition hover:bg-elevated hover:text-ink",
        active && "bg-elevated text-brand",
      )}
    >
      {children}
    </button>
  );
}

export const CanvasPane = forwardRef<
  CanvasPaneHandle,
  {
    content: string;
    mode: "streaming" | "editable";
    onSave?: (content: string, opts?: { checkpoint?: boolean; label?: string }) => void;
    onQuote?: (text: string) => void;
    autoApply?: boolean;
    onToggleAutoApply?: () => void;
    /** Shown in the toolbar in place of formatting controls while mode === "streaming". */
    statusState?: string | null;
    /** Source count once retrieval finishes, shown as "Found N sources" during grounding. */
    sourcesFound?: number | null;
    /** Revision history for the "History" dropdown; fetched lazily via onRequestRevisions. */
    revisions?: CanvasRevision[];
    revisionsLoading?: boolean;
    onRequestRevisions?: () => void;
    onRestoreRevision?: (revisionId: string) => void;
  }
>(function CanvasPane(
  {
    content,
    mode,
    onSave,
    onQuote,
    autoApply,
    onToggleAutoApply,
    statusState,
    sourcesFound,
    revisions,
    revisionsLoading,
    onRequestRevisions,
    onRestoreRevision,
  },
  ref,
) {
  const editorRef = useRef<HTMLDivElement>(null);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const initializedRef = useRef(false);
  const [selectionRef, setSelectionRef] = useState<{
    getBoundingClientRect: () => DOMRect;
  } | null>(null);
  const [copied, setCopied] = useState(false);
  const [previewMode, setPreviewMode] = useState(false);
  const [previewText, setPreviewText] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);

  const { refs, floatingStyles } = useFloating({
    open: !!selectionRef,
    placement: "top",
    middleware: [offset(8), flip(), shift({ padding: 8 })],
    whileElementsMounted: autoUpdate,
  });

  useEffect(() => {
    if (selectionRef) refs.setReference(selectionRef);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectionRef]);

  useEffect(() => {
    if (mode !== "streaming" || !editorRef.current) return;
    editorRef.current.textContent = content;
    editorRef.current.scrollTop = editorRef.current.scrollHeight;
  }, [content, mode]);

  useEffect(() => {
    if (mode !== "editable" || initializedRef.current || !editorRef.current) return;
    editorRef.current.textContent = content;
    initializedRef.current = true;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  const handleInput = () => {
    if (!onSave || !editorRef.current) return;
    const text = editorRef.current.textContent ?? "";
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => onSave(text), SAVE_DEBOUNCE_MS);
  };

  const handleBlur = () => {
    if (!onSave || !editorRef.current) return;
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    onSave(editorRef.current.textContent ?? "");
  };

  useEffect(() => {
    if (mode !== "editable") return;
    const handleSelectionChange = () => {
      const sel = window.getSelection();
      const anchorNode = sel?.anchorNode;
      if (!sel || sel.isCollapsed || !anchorNode || !editorRef.current?.contains(anchorNode)) {
        setSelectionRef(null);
        return;
      }
      const text = sel.toString().trim();
      if (!text) {
        setSelectionRef(null);
        return;
      }
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      setSelectionRef({ getBoundingClientRect: () => rect });
    };
    document.addEventListener("selectionchange", handleSelectionChange);
    return () => document.removeEventListener("selectionchange", handleSelectionChange);
  }, [mode]);

  const handleQuote = () => {
    const sel = window.getSelection();
    const text = sel?.toString().trim();
    if (text) onQuote?.(text);
    setSelectionRef(null);
    sel?.removeAllRanges();
  };

  const wrapSelection = (before: string, after: string = before) => {
    const el = editorRef.current;
    if (!el || mode !== "editable") return;
    el.focus();
    const sel = window.getSelection();
    const range = sel?.rangeCount ? sel.getRangeAt(0) : null;
    if (!sel || !range || !el.contains(range.commonAncestorContainer)) return;
    document.execCommand("insertText", false, `${before}${sel.toString()}${after}`);
    handleInput();
  };

  const prefixLines = (prefix: string) => {
    const el = editorRef.current;
    if (!el || mode !== "editable") return;
    el.focus();
    const sel = window.getSelection();
    const range = sel?.rangeCount ? sel.getRangeAt(0) : null;
    if (!sel || !range || !el.contains(range.commonAncestorContainer)) return;
    const selected = sel.toString();
    const replacement = selected
      ? selected
          .split("\n")
          .map((line) => `${prefix}${line}`)
          .join("\n")
      : prefix;
    document.execCommand("insertText", false, replacement);
    handleInput();
  };

  const copyCanvas = async () => {
    const text = editorRef.current?.textContent ?? content;
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  const downloadCanvas = () => {
    const text = editorRef.current?.textContent ?? content;
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "prompt.md";
    a.click();
    URL.revokeObjectURL(url);
  };

  const toggleHistory = () => {
    setHistoryOpen((prev) => {
      const next = !prev;
      if (next) onRequestRevisions?.();
      return next;
    });
  };

  const restoreRevision = (revisionId: string) => {
    onRestoreRevision?.(revisionId);
    setHistoryOpen(false);
  };

  const togglePreview = () => {
    setPreviewMode((prev) => {
      const next = !prev;
      if (next) setPreviewText(editorRef.current?.textContent ?? content);
      return next;
    });
  };

  useImperativeHandle(ref, () => ({
    applyEdits(edits: { find: string; replace: string }[]): boolean {
      const el = editorRef.current;
      if (!el || edits.length === 0) return false;
      let text = el.textContent ?? "";
      if (!edits.every((e) => text.includes(e.find))) return false;
      for (const { find, replace } of edits) {
        text = text.replace(find, replace);
      }
      el.textContent = text;
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      onSave?.(text, { checkpoint: true, label: "AI edit applied" });
      setPreviewText(text);
      return true;
    },
    setContent(text: string) {
      const el = editorRef.current;
      if (!el) return;
      el.textContent = text;
      setPreviewText(text);
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    },
  }));

  return (
    <div className="relative flex h-full min-h-0 flex-col rounded-[12px] border border-line bg-surface shadow-card">
      <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-line px-2">
        <div className="flex items-center gap-0.5">
          {mode !== "streaming" &&
            !previewMode && (
              <>
                <ToolbarButton label="Bold" onClick={() => wrapSelection("**")}>
                  <Bold className="h-3.5 w-3.5" />
                </ToolbarButton>
                <ToolbarButton label="Italic" onClick={() => wrapSelection("*")}>
                  <Italic className="h-3.5 w-3.5" />
                </ToolbarButton>
                <ToolbarButton label="Code" onClick={() => wrapSelection("`")}>
                  <Code className="h-3.5 w-3.5" />
                </ToolbarButton>
                <ToolbarButton label="Heading" onClick={() => prefixLines("## ")}>
                  <Heading2 className="h-3.5 w-3.5" />
                </ToolbarButton>
                <ToolbarButton label="Bullet list" onClick={() => prefixLines("- ")}>
                  <List className="h-3.5 w-3.5" />
                </ToolbarButton>
              </>
            )}
        </div>
        <div className="flex items-center gap-1">
          {onToggleAutoApply && (
            <button
              type="button"
              onClick={onToggleAutoApply}
              title="Auto-apply edits the assistant proposes"
              className={cn(
                "flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium transition",
                autoApply ? "bg-brand/10 text-brand" : "text-ink-muted hover:bg-elevated hover:text-ink",
              )}
            >
              <Zap className={cn("h-3.5 w-3.5", autoApply && "fill-current")} />
              Auto-apply
            </button>
          )}
          {mode === "editable" && (
            <button
              type="button"
              onClick={togglePreview}
              title={previewMode ? "Back to editing" : "Preview rendered markdown"}
              className={cn(
                "flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium transition",
                previewMode ? "bg-brand/10 text-brand" : "text-ink-muted hover:bg-elevated hover:text-ink",
              )}
            >
              {previewMode ? <Pencil className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              {previewMode ? "Edit" : "Preview"}
            </button>
          )}
          {mode === "editable" && (onRequestRevisions || onRestoreRevision) && (
            <div className="relative">
              <button
                type="button"
                onClick={toggleHistory}
                title="Revision history"
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium transition",
                  historyOpen ? "bg-brand/10 text-brand" : "text-ink-muted hover:bg-elevated hover:text-ink",
                )}
              >
                <History className="h-3.5 w-3.5" />
                History
              </button>
              {historyOpen && (
                <>
                  <div className="fixed inset-0 z-40" onClick={() => setHistoryOpen(false)} />
                  <div className="absolute right-0 top-full z-50 mt-1 w-72 rounded-lg border border-line bg-surface shadow-lg">
                    {revisionsLoading ? (
                      <p className="px-3 py-3 text-[11.5px] text-ink-muted">Loading…</p>
                    ) : !revisions || revisions.length === 0 ? (
                      <p className="px-3 py-3 text-[11.5px] text-ink-muted">
                        No earlier versions yet — checkpoints are saved automatically when the
                        assistant applies an edit.
                      </p>
                    ) : (
                      <ul className="max-h-72 divide-y divide-line overflow-y-auto">
                        {[...revisions].reverse().map((rev) => (
                          <li key={rev.id} className="flex items-center justify-between gap-2 px-3 py-2">
                            <div className="min-w-0">
                              <p className="truncate text-[11.5px] font-medium text-ink">
                                {rev.label || "Saved version"}
                              </p>
                              <p className="text-[10.5px] text-ink-muted">
                                {new Date(rev.created_at).toLocaleString()}
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => restoreRevision(rev.id)}
                              title="Restore this version"
                              className="flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[10.5px] font-medium text-brand hover:bg-brand/10"
                            >
                              <RotateCcw className="h-3 w-3" />
                              Restore
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </>
              )}
            </div>
          )}
          {mode === "editable" && (
            <button
              type="button"
              onClick={downloadCanvas}
              disabled={!content}
              title="Download as Markdown"
              className="flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium text-ink-muted transition hover:bg-elevated hover:text-ink disabled:pointer-events-none disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" />
              Download
            </button>
          )}
          <button
            type="button"
            onClick={() => void copyCanvas()}
            disabled={!content}
            className="flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium text-ink-muted transition hover:bg-elevated hover:text-ink disabled:pointer-events-none disabled:opacity-40"
          >
            {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
      </div>
      <div
        className={cn(
          "relative min-h-0 flex-1 overflow-auto",
          previewMode && "hidden",
        )}
      >
        <div
          ref={editorRef}
          contentEditable={mode === "editable"}
          suppressContentEditableWarning
          spellCheck={false}
          onInput={handleInput}
          onBlur={handleBlur}
          className={cn(
            "whitespace-pre-wrap break-words px-6 py-5 text-[13px] leading-relaxed text-ink-soft outline-none",
            mode === "editable" && "cursor-text",
          )}
        />
        <AnimatePresence>
          {mode === "streaming" && !content && (
            <motion.div
              key="canvas-streaming-hero"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2 }}
              className="absolute inset-0 flex items-center justify-center bg-surface"
            >
              <CanvasStreamingHero state={statusState ?? null} sourcesFound={sourcesFound} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>
      {previewMode && (
        <div className="min-h-0 flex-1 overflow-auto px-6 py-5">
          <MessageResponse className="text-[13px] leading-relaxed text-ink-soft">
            {previewText}
          </MessageResponse>
        </div>
      )}
      {selectionRef && (
        <div ref={refs.setFloating} style={floatingStyles} className="z-50">
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={handleQuote}
            className="flex items-center gap-1.5 rounded-lg bg-brand px-2.5 py-1.5 text-[11.5px] font-medium text-white shadow-lg transition hover:bg-brand-hover"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" />
            Ask about this
          </button>
        </div>
      )}
    </div>
  );
});
