"use client";

import { autoUpdate, flip, offset, shift, useFloating } from "@floating-ui/react";
import {
  Bold,
  Check,
  Code,
  Copy,
  Eye,
  Heading2,
  Italic,
  List,
  MessageSquarePlus,
  Pencil,
  Zap,
} from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { MessageResponse } from "@/components/ai-elements/message";
import { cn } from "@/lib/utils";

const SAVE_DEBOUNCE_MS = 600;

export interface CanvasPaneHandle {
  /**
   * Applies a batch of find/replace edits to the live DOM, all-or-nothing: if any
   * `find` isn't currently present (canvas changed since the edits were proposed),
   * nothing is applied and this returns false.
   */
  applyEdits: (edits: { find: string; replace: string }[]) => boolean;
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
    onSave?: (content: string) => void;
    onQuote?: (text: string) => void;
    autoApply?: boolean;
    onToggleAutoApply?: () => void;
    /** Shown in the toolbar in place of formatting controls while mode === "streaming". */
    statusState?: string | null;
  }
>(function CanvasPane(
  { content, mode, onSave, onQuote, autoApply, onToggleAutoApply, statusState },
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
      onSave?.(text);
      setPreviewText(text);
      return true;
    },
  }));

  return (
    <div className="relative flex h-full min-h-0 flex-col rounded-[12px] border border-line bg-surface shadow-card">
      <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-line px-2">
        <div className="flex items-center gap-0.5">
          {mode === "streaming" ? (
            <span className="flex items-center gap-1.5 px-1 text-[11px] text-ink-muted">
              <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-brand" />
              {statusState === "searching codebase" || statusState === "searching"
                ? "Searching codebase…"
                : statusState === "indexing file summaries"
                  ? "Reading file summaries…"
                  : statusState === "reasoning about architecture"
                  ? "Reasoning about architecture…"
                  : statusState === "locating related files" || statusState === "locating files"
                    ? "Locating related files…"
                    : statusState === "composing prompt"
                      ? "Composing prompt…"
                      : statusState === "understanding codebase"
                        ? "Understanding codebase…"
                        : "Working…"}
            </span>
          ) : (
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
            )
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
          "min-h-0 flex-1 overflow-auto",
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
