export interface ToolInputStartEvent {
  toolCallId: string;
  toolName: string;
}

export interface ToolInputAvailableEvent {
  toolCallId: string;
  toolName: string;
  input: Record<string, unknown>;
}

export interface ToolOutputAvailableEvent {
  toolCallId: string;
  output: Record<string, unknown>;
}

export interface ToolOutputErrorEvent {
  toolCallId: string;
  errorText: string;
}

export interface AiSdkStreamHandlers {
  onTextDelta?: (delta: string) => void;
  onReasoningStart?: () => void;
  onReasoningDelta?: (delta: string) => void;
  onReasoningEnd?: () => void;
  onToolInputStart?: (event: ToolInputStartEvent) => void;
  onToolInputAvailable?: (event: ToolInputAvailableEvent) => void;
  onToolOutputAvailable?: (event: ToolOutputAvailableEvent) => void;
  onToolOutputError?: (event: ToolOutputErrorEvent) => void;
  onDataContext?: (data: Record<string, unknown>) => void;
  onStatus?: (state: string, data?: Record<string, unknown>) => void;
  onTitle?: (title: string) => void;
  onFinish?: () => void;
  onError?: (message: string) => void;
}

export async function parseAiSdkStream(
  response: Response,
  handlers: AiSdkStreamHandlers,
): Promise<void> {
  if (!response.ok || !response.body) {
    handlers.onError?.(`Request failed (${response.status})`);
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";

    for (const line of lines) {
      if (!line.startsWith("data: ")) continue;
      const payload = line.slice(6).trim();
      if (!payload || payload === "[DONE]") continue;

      try {
        const part = JSON.parse(payload) as { type?: string; [key: string]: unknown };
        switch (part.type) {
          case "text-delta":
            handlers.onTextDelta?.(String(part.delta ?? ""));
            break;
          case "reasoning-start":
            handlers.onReasoningStart?.();
            break;
          case "reasoning-delta":
            handlers.onReasoningDelta?.(String(part.delta ?? ""));
            break;
          case "reasoning-end":
            handlers.onReasoningEnd?.();
            break;
          case "tool-input-start":
            handlers.onToolInputStart?.({
              toolCallId: String(part.toolCallId ?? ""),
              toolName: String(part.toolName ?? ""),
            });
            break;
          case "tool-input-available":
            handlers.onToolInputAvailable?.({
              toolCallId: String(part.toolCallId ?? ""),
              toolName: String(part.toolName ?? ""),
              input: (part.input ?? {}) as Record<string, unknown>,
            });
            break;
          case "tool-output-available":
            handlers.onToolOutputAvailable?.({
              toolCallId: String(part.toolCallId ?? ""),
              output: (part.output ?? {}) as Record<string, unknown>,
            });
            break;
          case "tool-output-error":
            handlers.onToolOutputError?.({
              toolCallId: String(part.toolCallId ?? ""),
              errorText: String(part.errorText ?? "Tool call failed"),
            });
            break;
          case "data-context":
            handlers.onDataContext?.((part.data ?? {}) as Record<string, unknown>);
            break;
          case "data-title": {
            const title = (part.data as { title?: string } | undefined)?.title;
            if (title) handlers.onTitle?.(title);
            break;
          }
          case "data-status": {
            const data = part.data as { state?: string } | undefined;
            if (data?.state) handlers.onStatus?.(data.state, data as Record<string, unknown>);
            break;
          }
          case "error":
            handlers.onError?.(String(part.errorText ?? "The model failed to respond."));
            break;
          case "finish":
            handlers.onFinish?.();
            break;
          default:
            break;
        }
      } catch {}
    }
  }
}
