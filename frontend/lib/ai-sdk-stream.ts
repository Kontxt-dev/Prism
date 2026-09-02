export interface PlanningOption {
  id: string;
  label: string;
  description: string;
  implies?: string;
}

export interface PlanningQuestion {
  id: string;
  header: string;
  question: string;
  why_blocking?: string;
  multi_select: boolean;
  recommended?: string;
  options: PlanningOption[];
}

export interface PlanningInference {
  claim: string;
  confidence?: number;
}

export interface AiSdkStreamHandlers {
  onTextDelta?: (delta: string) => void;
  onDataContext?: (data: Record<string, unknown>) => void;
  onStatus?: (state: string) => void;
  onTitle?: (title: string) => void;
  onQuestions?: (data: { round: number; questions: PlanningQuestion[] }) => void;
  onInferences?: (inferences: PlanningInference[]) => void;
  onPlanning?: (data: Record<string, unknown>) => void;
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
          case "data-context":
            handlers.onDataContext?.((part.data ?? {}) as Record<string, unknown>);
            break;
          case "data-title": {
            const title = (part.data as { title?: string } | undefined)?.title;
            if (title) handlers.onTitle?.(title);
            break;
          }
          case "data-status": {
            const state = (part.data as { state?: string } | undefined)?.state;
            if (state) handlers.onStatus?.(state);
            break;
          }
          case "data-questions": {
            const data = (part.data ?? {}) as { round?: number; questions?: PlanningQuestion[] };
            handlers.onQuestions?.({
              round: Number(data.round ?? 0),
              questions: Array.isArray(data.questions) ? data.questions : [],
            });
            break;
          }
          case "data-inferences": {
            const inf = (part.data as { inferences?: PlanningInference[] } | undefined)?.inferences;
            if (Array.isArray(inf)) handlers.onInferences?.(inf);
            break;
          }
          case "data-planning":
            handlers.onPlanning?.((part.data ?? {}) as Record<string, unknown>);
            break;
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
