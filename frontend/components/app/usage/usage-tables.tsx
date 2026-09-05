"use client";

import type { TeamUsageMemberRow, UsageBreakdownRow } from "@/lib/api";
import { cn } from "@/lib/utils";
import { formatTokens, formatUsd, operationColor } from "./usage-charts";

function Th({ children, numeric }: { children: React.ReactNode; numeric?: boolean }) {
  return (
    <th
      scope="col"
      className={cn(
        "whitespace-nowrap px-3 py-2 text-[11px] font-medium text-ink-faint",
        numeric ? "text-right" : "text-left",
      )}
    >
      {children}
    </th>
  );
}

function Td({
  children,
  numeric,
  muted,
}: {
  children: React.ReactNode;
  numeric?: boolean;
  muted?: boolean;
}) {
  return (
    <td
      className={cn(
        "whitespace-nowrap px-3 py-2.5 text-[13px]",
        numeric && "text-right tabular-nums",
        muted ? "text-ink-muted" : "text-ink",
      )}
    >
      {children}
    </td>
  );
}

/**
 * The token split is the point of this table: input, cached input, output and
 * thinking are priced differently, and thinking was invisible before metering
 * existed — so it gets its own column rather than being folded into output.
 */
export function TokenBreakdownTable({
  rows,
  label,
  showSwatch,
  emptyMessage = "Nothing recorded in this range.",
}: {
  rows: UsageBreakdownRow[];
  label: string;
  showSwatch?: boolean;
  emptyMessage?: string;
}) {
  if (!rows.length) {
    return <p className="px-5 py-6 text-[13px] text-ink-muted">{emptyMessage}</p>;
  }
  const totalCost = rows.reduce((sum, row) => sum + row.cost_usd, 0);

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] border-collapse">
        <thead className="border-b border-line">
          <tr>
            <Th>{label}</Th>
            <Th numeric>Calls</Th>
            <Th numeric>Input</Th>
            <Th numeric>Cached</Th>
            <Th numeric>Output</Th>
            <Th numeric>Thinking</Th>
            <Th numeric>Cost</Th>
            <Th numeric>Share</Th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row) => (
            <tr key={row.key || "unattributed"} className="hover:bg-surface-muted/40">
              <Td>
                <span className="inline-flex items-center gap-2">
                  {showSwatch && (
                    <span
                      className="h-2.5 w-2.5 shrink-0 rounded-[3px]"
                      style={{ backgroundColor: operationColor(row.key) }}
                    />
                  )}
                  <span className="font-medium">{row.key || "Unattributed"}</span>
                </span>
              </Td>
              <Td numeric muted>
                {row.requests.toLocaleString()}
              </Td>
              <Td numeric muted>
                {formatTokens(row.billable_input_tokens)}
              </Td>
              <Td numeric muted>
                {row.cached_prompt_tokens ? formatTokens(row.cached_prompt_tokens) : "—"}
              </Td>
              <Td numeric muted>
                {formatTokens(row.output_tokens)}
              </Td>
              <Td numeric muted>
                {row.thoughts_tokens ? formatTokens(row.thoughts_tokens) : "—"}
              </Td>
              <Td numeric>
                <span className="font-medium">{formatUsd(row.cost_usd)}</span>
              </Td>
              <Td numeric muted>
                {totalCost > 0 ? `${((row.cost_usd / totalCost) * 100).toFixed(1)}%` : "—"}
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function TeamUsageTable({
  rows,
  emptyMessage = "No Gemini usage recorded for this team yet.",
}: {
  rows: TeamUsageMemberRow[];
  emptyMessage?: string;
}) {
  if (!rows.length) {
    return <p className="px-5 py-6 text-[13px] text-ink-muted">{emptyMessage}</p>;
  }
  const totalCost = rows.reduce((sum, row) => sum + row.cost_usd, 0);

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] border-collapse">
        <thead className="border-b border-line">
          <tr>
            <Th>Member</Th>
            <Th numeric>Calls</Th>
            <Th numeric>Input</Th>
            <Th numeric>Output</Th>
            <Th numeric>Thinking</Th>
            <Th numeric>Total tokens</Th>
            <Th numeric>Cost</Th>
            <Th numeric>Share</Th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row) => (
            <tr key={row.user_id || "unattributed"} className="hover:bg-surface-muted/40">
              <Td>
                <span className="font-medium">
                  {row.full_name || row.email || "Unattributed"}
                </span>
                {row.full_name && row.email && (
                  <span className="ml-2 text-[11px] text-ink-faint">{row.email}</span>
                )}
              </Td>
              <Td numeric muted>
                {row.requests.toLocaleString()}
              </Td>
              <Td numeric muted>
                {formatTokens(row.billable_input_tokens)}
              </Td>
              <Td numeric muted>
                {formatTokens(row.output_tokens)}
              </Td>
              <Td numeric muted>
                {row.thoughts_tokens ? formatTokens(row.thoughts_tokens) : "—"}
              </Td>
              <Td numeric muted>
                {formatTokens(row.total_tokens)}
              </Td>
              <Td numeric>
                <span className="font-medium">{formatUsd(row.cost_usd)}</span>
              </Td>
              <Td numeric muted>
                {totalCost > 0 ? `${((row.cost_usd / totalCost) * 100).toFixed(1)}%` : "—"}
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
