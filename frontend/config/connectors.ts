import type { ConnectorCategory } from "@/lib/types/backend";

export const CONNECTOR_CATEGORY_LABELS: Record<ConnectorCategory, string> = {
  ai_assistant: "AI assistants",
  dev_tool: "Dev tools",
  observability: "Observability",
};

export const CONNECTOR_ACCENT: Record<string, string> = {
  cursor: "cyan",
  claude: "violet",
  chatgpt: "emerald",
  jira: "blue",
  slack: "magenta",
  sentry: "orange",
};

export const BRIDGE_DOWNLOAD_URL = "https://prism.app/bridge/download";
