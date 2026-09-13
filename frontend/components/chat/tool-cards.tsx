"use client";

import { FileText, FolderTree, Regex, Search, Ticket } from "lucide-react";
import type { UIMessage } from "ai";
import { cn } from "@/lib/utils";

/** Shared wrapper styling: `spacious` is the roomier card look used by the
 * Enhance tab's Research trace; the default is the tight left-border strip
 * used inline in the main chat message trace. */
function cardWrapperClass(spacious: boolean) {
  return cn(
    "w-full",
    spacious
      ? "rounded-xl bg-elevated/40 px-3.5 py-3 text-[12.5px] leading-relaxed text-ink-soft"
      : "mb-2 border-l-2 border-line pl-2.5 text-[11px] text-ink-muted",
  );
}

export interface SearchToolOutput {
  query?: string;
  confidence?: number;
  result_count?: number;
  files?: string[];
  kind?: "tree" | "glob" | "not_found";
  path?: string;
  pattern?: string;
  directory_count?: number;
  file_count?: number;
  cached?: boolean;
  source?: "agent" | "index";
}

export interface SearchToolPart {
  type: "dynamic-tool";
  toolName: string;
  toolCallId: string;
  state: "input-streaming" | "input-available" | "output-available" | "output-error";
  input?: { query?: string; path?: string | null; pattern?: string | null };
  output?: SearchToolOutput;
  errorText?: string;
}

export function getToolParts(message: UIMessage): SearchToolPart[] {
  return (message.parts ?? []).filter(
    (p) =>
      (p as { type?: string }).type === "dynamic-tool" &&
      ((p as { toolName?: string }).toolName === "search_codebase" ||
        (p as { toolName?: string }).toolName === "list_files"),
  ) as unknown as SearchToolPart[];
}

export interface ReadFileToolOutput {
  kind?: "content" | "outline" | "not_found" | "no_content";
  path?: string;
  language?: string;
  total_lines?: number;
  start_line?: number;
  end_line?: number;
  lines_returned?: number;
  symbol?: string;
  symbol_count?: number;
  truncated?: boolean;
  cited_spans?: number;
  cached?: boolean;
  source?: "agent" | "index";
}

export interface ReadFileToolPart {
  type: "dynamic-tool";
  toolName: "read_file";
  toolCallId: string;
  state: "input-streaming" | "input-available" | "output-available" | "output-error";
  input?: { path?: string; symbol?: string | null; start_line?: number | null; end_line?: number | null };
  output?: ReadFileToolOutput;
  errorText?: string;
}

export function getReadFileParts(message: UIMessage): ReadFileToolPart[] {
  return (message.parts ?? []).filter(
    (p) =>
      (p as { type?: string }).type === "dynamic-tool" &&
      (p as { toolName?: string }).toolName === "read_file",
  ) as unknown as ReadFileToolPart[];
}

export function readFileLabel(part: ReadFileToolPart, state: "running" | "done" | "failed") {
  const path = part.input?.path ?? part.output?.path ?? "file";
  const symbol = part.input?.symbol ?? part.output?.symbol;

  if (state === "running") return symbol ? `Reading ${path} — ${symbol}` : `Reading ${path}`;
  if (state === "failed") return `Could not read ${path}`;

  const out = part.output;
  if (!out) return `Read ${path}`;
  if (out.kind === "not_found") return `File not found: ${path}`;
  if (out.kind === "no_content") return `No readable content in ${path}`;
  if (out.kind === "outline") {
    const count = out.symbol_count ?? 0;
    return `Outlined ${path} — ${count} symbol${count === 1 ? "" : "s"}`;
  }
  const range = out.start_line && out.end_line ? `:${out.start_line}-${out.end_line}` : "";
  const suffix = out.symbol ? ` — ${out.symbol}` : "";
  const cachedTag = out.cached ? " (cached)" : "";
  const liveTag = out.source === "agent" ? " (live)" : "";
  return `Read ${path}${range}${suffix}${cachedTag}${liveTag}`;
}

export function ReadFileCard({ part, spacious = false }: { part: ReadFileToolPart; spacious?: boolean }) {
  const running = part.state === "input-streaming" || part.state === "input-available";
  const failed = part.state === "output-error";
  const done = part.state === "output-available";

  return (
    <div className={cardWrapperClass(spacious)}>
      <div className="flex items-center gap-2">
        <FileText
          className={cn(spacious ? "h-4 w-4" : "h-3.5 w-3.5", "shrink-0", running && "animate-pulse")}
        />
        <span>
          {running && readFileLabel(part, "running")}
          {done && readFileLabel(part, "done")}
          {failed && readFileLabel(part, "failed")}
        </span>
      </div>
      {failed && part.errorText && <p className="mt-1 text-red-600">{part.errorText}</p>}
    </div>
  );
}

export function listingLabel(part: SearchToolPart, state: "running" | "done" | "failed") {
  const pattern = part.input?.pattern ?? part.output?.pattern;
  const path = part.input?.path ?? part.output?.path;
  const target = pattern ? `"${pattern}"` : path ? `${path}/` : "the file tree";

  if (state === "running") return `Browsing ${target}`;
  if (state === "failed") return `Could not browse ${target}`;
  if (part.output?.kind === "not_found") return `No match for ${target}`;

  const count = part.output?.file_count ?? 0;
  const plural = count === 1 ? "" : "s";
  const liveTag = part.output?.source === "agent" ? " (live)" : "";
  if (part.output?.kind === "glob") return `Found ${count} file${plural} matching ${target}${liveTag}`;
  const dirs = part.output?.directory_count ?? 0;
  return `Listed ${target} — ${dirs} folder${dirs === 1 ? "" : "s"}, ${count} file${plural}${liveTag}`;
}

export function ToolCallCard({ part, spacious = false }: { part: SearchToolPart; spacious?: boolean }) {
  const query = part.input?.query ?? part.output?.query;
  const running = part.state === "input-streaming" || part.state === "input-available";
  const failed = part.state === "output-error";
  const done = part.state === "output-available";
  const files = part.output?.files ?? [];
  const isListing = part.toolName === "list_files";
  const Icon = isListing ? FolderTree : Search;

  return (
    <div className={cardWrapperClass(spacious)}>
      <div className="flex items-center gap-2">
        <Icon
          className={cn(spacious ? "h-4 w-4" : "h-3.5 w-3.5", "shrink-0", running && "animate-pulse")}
        />
        <span>
          {isListing
            ? listingLabel(part, running ? "running" : failed ? "failed" : "done")
            : (
              <>
                {running && `Searching codebase${query ? ` for "${query}"` : "…"}`}
                {done &&
                  `Searched codebase${query ? ` for "${query}"` : ""} — ${part.output?.result_count ?? 0} result${part.output?.result_count === 1 ? "" : "s"}`}
                {failed && `Search failed${query ? ` for "${query}"` : ""}`}
              </>
            )}
        </span>
        {done && typeof part.output?.confidence === "number" && (
          <span className="text-[10px] text-ink-faint">confidence {part.output.confidence.toFixed(2)}</span>
        )}
      </div>
      {done && files.length > 0 && (
        <ul
          className={cn(
            "mt-1.5 list-disc pl-5 text-ink-faint",
            spacious ? "space-y-1 text-[11.5px]" : "space-y-0.5 text-[10.5px]",
          )}
        >
          {files.map((f, i) => (
            <li key={i}>{f}</li>
          ))}
        </ul>
      )}
      {failed && part.errorText && <p className="mt-1 text-red-600">{part.errorText}</p>}
    </div>
  );
}

export interface GrepFileToolOutput {
  kind?: "matches" | "empty" | "invalid_pattern";
  pattern?: string;
  path?: string;
  match_count?: number;
  truncated?: boolean;
  files?: string[];
  cached?: boolean;
  source?: "agent" | "index";
}

export interface GrepFileToolPart {
  type: "dynamic-tool";
  toolName: "grep_files";
  toolCallId: string;
  state: "input-streaming" | "input-available" | "output-available" | "output-error";
  input?: { pattern?: string; path?: string | null; case_sensitive?: boolean };
  output?: GrepFileToolOutput;
  errorText?: string;
}

export function getGrepFileParts(message: UIMessage): GrepFileToolPart[] {
  return (message.parts ?? []).filter(
    (p) =>
      (p as { type?: string }).type === "dynamic-tool" &&
      (p as { toolName?: string }).toolName === "grep_files",
  ) as unknown as GrepFileToolPart[];
}

export interface WorkItemToolOutput {
  work_key?: string;
  title?: string;
  status?: string;
  provider?: string;
  query?: string;
  result_count?: number;
  top_result?: {
    work_key?: string;
    title?: string;
    status?: string;
    provider?: string;
    score?: number;
  } | null;
  requirements_count?: number;
  code_files_count?: number;
  ambiguous?: boolean;
  candidates?: Array<{ work_key: string; title: string }>;
}

function providerLabel(provider?: string | null): string | null {
  if (!provider) return null;
  if (provider === "jira") return "Jira";
  if (provider === "notion") return "Notion";
  if (provider === "linear") return "Linear";
  return provider.charAt(0).toUpperCase() + provider.slice(1);
}

export interface WorkItemToolPart {
  type: "dynamic-tool";
  toolName: "get_work_item" | "search_work" | "inspect_context";
  toolCallId: string;
  state: "input-streaming" | "input-available" | "output-available" | "output-error";
  input?: { work_key?: string; query?: string; live?: boolean; limit?: number };
  output?: WorkItemToolOutput;
  errorText?: string;
}

export function workItemLabel(part: WorkItemToolPart, state: "running" | "done" | "failed") {
  const name = part.toolName;
  if (name === "search_work") {
    const q = part.input?.query ?? part.output?.query;
    if (state === "running") return `Searching tickets${q ? ` for "${q}"` : "…"}`;
    if (state === "failed") return `Ticket search failed${q ? ` for "${q}"` : ""}`;
    const count = part.output?.result_count ?? 0;
    return `Searched tickets${q ? ` for "${q}"` : ""} — ${count} result${count === 1 ? "" : "s"}`;
  }
  const key = part.input?.work_key ?? part.output?.work_key ?? "ticket";
  const verb = name === "inspect_context" ? "Inspect" : "Fetch";
  if (state === "running") return `${verb}ing ${key}…`;
  if (state === "failed") return `Failed to fetch ${key}`;
  const title = part.output?.title ? `: ${part.output.title}` : "";
  return `${verb}ed ${key}${title}`;
}

export function WorkItemCard({ part, spacious = false }: { part: WorkItemToolPart; spacious?: boolean }) {
  const running = part.state === "input-streaming" || part.state === "input-available";
  const failed = part.state === "output-error";
  const done = part.state === "output-available";
  const topResult = part.output?.top_result;
  const provider = providerLabel(part.output?.provider ?? topResult?.provider);

  return (
    <div className={cardWrapperClass(spacious)}>
      <div className="flex items-center gap-2">
        <Ticket
          className={cn(spacious ? "h-4 w-4" : "h-3.5 w-3.5", "shrink-0", running && "animate-pulse")}
        />
        <span>
          {running && workItemLabel(part, "running")}
          {done && workItemLabel(part, "done")}
          {failed && workItemLabel(part, "failed")}
        </span>
        {done && provider && (
          <span className="rounded bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-ink-faint">
            {provider}
          </span>
        )}
        {done && part.output?.status && (
          <span className="text-[10px] text-ink-faint">{part.output.status}</span>
        )}
      </div>
      {done && topResult && (
        <p className={cn("mt-1 text-ink-faint", spacious ? "text-[11.5px]" : "text-[10.5px]")}>
          {topResult.work_key}: {topResult.title}
        </p>
      )}
      {failed && part.errorText && <p className="mt-1 text-red-600">{part.errorText}</p>}
    </div>
  );
}

export type TraceToolPart = SearchToolPart | ReadFileToolPart | GrepFileToolPart | WorkItemToolPart;

const TRACE_TOOL_NAMES = new Set([
  "search_codebase",
  "list_files",
  "read_file",
  "grep_files",
  "get_work_item",
  "search_work",
  "inspect_context",
]);

/** All search/read/grep tool parts in the order the model actually called
 * them, so the chat trace shows real chronology instead of grouping every
 * search card before every read card. */
export function getTraceParts(message: UIMessage): TraceToolPart[] {
  return (message.parts ?? []).filter(
    (p) =>
      (p as { type?: string }).type === "dynamic-tool" &&
      TRACE_TOOL_NAMES.has((p as { toolName?: string }).toolName ?? ""),
  ) as unknown as TraceToolPart[];
}

export function grepFileLabel(part: GrepFileToolPart, state: "running" | "done" | "failed") {
  const pattern = part.input?.pattern ?? part.output?.pattern;
  const path = part.input?.path ?? part.output?.path;
  const target = pattern ? `"${pattern}"${path ? ` in ${path}/` : ""}` : "the codebase";

  if (state === "running") return `Grepping for ${target}`;
  if (state === "failed") return `Grep failed for ${target}`;

  const out = part.output;
  if (out?.kind === "invalid_pattern") return `Invalid pattern: ${target}`;
  if (out?.kind === "empty") return `No matches for ${target}`;

  const count = out?.match_count ?? 0;
  const plural = count === 1 ? "" : "es";
  const liveTag = out?.source === "agent" ? " (live)" : "";
  const cachedTag = out?.cached ? " (cached)" : "";
  const truncatedTag = out?.truncated ? "+" : "";
  return `Grepped ${target} — ${count}${truncatedTag} match${plural}${liveTag}${cachedTag}`;
}

export function GrepFileCard({ part, spacious = false }: { part: GrepFileToolPart; spacious?: boolean }) {
  const running = part.state === "input-streaming" || part.state === "input-available";
  const failed = part.state === "output-error";
  const done = part.state === "output-available";
  const files = part.output?.files ?? [];

  return (
    <div className={cardWrapperClass(spacious)}>
      <div className="flex items-center gap-2">
        <Regex
          className={cn(spacious ? "h-4 w-4" : "h-3.5 w-3.5", "shrink-0", running && "animate-pulse")}
        />
        <span>
          {running && grepFileLabel(part, "running")}
          {done && grepFileLabel(part, "done")}
          {failed && grepFileLabel(part, "failed")}
        </span>
      </div>
      {done && files.length > 0 && (
        <ul
          className={cn(
            "mt-1.5 list-disc pl-5 text-ink-faint",
            spacious ? "space-y-1 text-[11.5px]" : "space-y-0.5 text-[10.5px]",
          )}
        >
          {files.map((f, i) => (
            <li key={i}>{f}</li>
          ))}
        </ul>
      )}
      {failed && part.errorText && <p className="mt-1 text-red-600">{part.errorText}</p>}
    </div>
  );
}
