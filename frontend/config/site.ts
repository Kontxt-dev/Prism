export const siteConfig = {
  name: "Prism",
  tagline: "The orchestration layer between your stack and any AI assistant",
  description:
    "Connect your codebase and dev tools to any AI assistant. Prism turns raw context into scoped, ready-to-run prompts.",
  url: "http://localhost:3000",
} as const;

export const navLinks = [
  { label: "Features", href: "#features" },
  { label: "Pipeline", href: "#pipeline" },
  { label: "Integrations", href: "#integrations" },
] as const;

export const heroContent = {
  eyebrow: "Prompt orchestration platform",
  headline: ["Plan smarter.", "Scope safer.", "Run anywhere."],
  subheadline:
    "One orchestration layer between your stack and every AI assistant. Gather context once, scope every change, export prompts that actually ship.",
  primaryCta: "Get early access",
  secondaryCta: "See how it works",
} as const;

export const heroWorkflow = {
  contextLabel: "Context from your stack",
  contextSources: [
    { label: "Codebase", detail: "Files & structure" },
    { label: "Logs & errors", detail: "Runtime signals" },
    { label: "Issues & PRs", detail: "Work tracking" },
    { label: "Your input", detail: "Tasks & ideas" },
  ],
  taskExample: "Add refresh token support — minimal changes, max 3 files",
  processLabel: "Prism orchestrates",
  processSteps: ["Parse intent", "Scope guard", "Optimize"],
  promptExample:
    "Add refresh token support to existing JWT auth. Inspect auth/router.py first. Max 3 files, no architecture changes, follow existing patterns.",
  exportLabel: "Export to any AI tool",
  exportTargets: ["Cursor", "Claude", "GPT", "Copilot", "+ more"],
} as const;

export const stats = [
  { value: "Any AI", label: "Tool-agnostic export" },
  { value: "30–50%", label: "Fewer wasted tokens" },
  { value: "<60s", label: "To first prompt" },
  { value: "100%", label: "Local-first ready" },
] as const;

export const features = [
  {
    title: "Intent parsing",
    description:
      "Extracts goals, complexity, and missing info from tasks, tickets, logs, or plain-language input.",
    accent: "cyan",
  },
  {
    title: "Scope guard",
    description:
      "Enforces change budgets so AI assistants don't rewrite your entire codebase on a small fix.",
    accent: "violet",
  },
  {
    title: "Execution graphs",
    description:
      "Breaks work into ordered prompt nodes — inspect, implement, verify — with clear dependencies.",
    accent: "magenta",
  },
  {
    title: "Prompt optimization",
    description:
      "Adds constraints, verification steps, and learned patterns from your past runs and feedback.",
    accent: "blue",
  },
  {
    title: "Stack awareness",
    description:
      "Pulls context from your codebase and connected dev tools — not one vendor, your whole workflow.",
    accent: "cyan",
  },
  {
    title: "Universal export",
    description:
      "Copy-ready prompts for any AI assistant. Prism plans and scopes — your tool of choice executes.",
    accent: "violet",
  },
] as const;

export const pipelineSteps = [
  { step: "01", title: "Gather context", detail: "Codebase, tools, user input" },
  { step: "02", title: "Parse intent", detail: "Goal, complexity, gaps" },
  { step: "03", title: "Scope guard", detail: "Change budget & policy" },
  { step: "04", title: "Build graph", detail: "Ordered prompt nodes" },
  { step: "05", title: "Optimize", detail: "Constraints + memory" },
  { step: "06", title: "Export", detail: "Any AI tool you use" },
] as const;

export const integrationGroups = [
  {
    label: "Export to",
    title: "AI assistants",
    lead: "Scoped, copy-ready prompts for whatever assistant your team already uses — no rewrites when you switch tools.",
    items: [
      {
        name: "Cursor",
        detail: "Agent prompts with file scope, change budgets, and verification steps",
        status: "ready" as const,
      },
      {
        name: "Claude",
        detail: "Structured context blocks for reasoning, review, and long-form tasks",
        status: "ready" as const,
      },
      {
        name: "ChatGPT",
        detail: "Constrained prompts with acceptance criteria and explicit boundaries",
        status: "ready" as const,
      },
      {
        name: "Copilot",
        detail: "Inline instructions scoped to relevant files and existing patterns",
        status: "ready" as const,
      },
      {
        name: "Ollama",
        detail: "Local models with the same orchestration and scope guardrails",
        status: "ready" as const,
      },
      {
        name: "More coming",
        detail: "OpenAI-compatible endpoints and internal model gateways",
        status: "soon" as const,
      },
    ],
  },
  {
    label: "Context from",
    title: "Dev tool sources",
    lead: "Pull signals from wherever your work lives — expandable by design, not tied to a single vendor.",
    items: [
      {
        name: "Codebase index",
        detail: "Files, structure, dependencies, and patterns across your repository",
        status: "ready" as const,
      },
      {
        name: "Git & PRs",
        detail: "Branches, diffs, review threads, and merge history",
        status: "ready" as const,
      },
      {
        name: "Error monitoring",
        detail: "Stack traces, frequency trends, and production regressions",
        status: "ready" as const,
      },
      {
        name: "CI / CD",
        detail: "Pipeline failures, test output, and deployment context",
        status: "soon" as const,
      },
      {
        name: "Issue trackers",
        detail: "Tickets, sprint scope, and acceptance criteria",
        status: "soon" as const,
      },
      {
        name: "Custom MCP",
        detail: "Your own data sources via the Model Context Protocol",
        status: "soon" as const,
      },
    ],
  },
] as const;

export const integrationsContent = {
  eyebrow: "Integrations",
  title: "Built to connect — not lock you in",
  description:
    "Plug into the AI assistants and dev tools you already use. More integrations ship continuously — the architecture is built for it.",
  centerMotto: "Prism plans. Your AI tool executes.",
} as const;

export const ctaContent = {
  eyebrow: "Built for how you actually work",
  title: "One layer. Every tool. Safer AI development.",
  description:
    "Stop rewriting prompts for every assistant. Connect your stack once, scope every change, and ship with whatever AI tool fits the task.",
  primary: "Get early access",
  secondary: "Sign in",
} as const;

export const authContent = {
  termsVersion: "2025-06-21",
  termsTitle: "Prism Terms of Service & Privacy Consent",
  termsSections: [
    {
      title: "1. Service description",
      body: "Prism is a prompt orchestration platform that helps you gather context, scope changes, and export structured prompts to AI assistants you choose.",
    },
    {
      title: "2. Account & security",
      body: "You are responsible for keeping your login credentials secure. Do not share your password. Notify us promptly if you suspect unauthorized access to your account.",
    },
    {
      title: "3. Acceptable use",
      body: "You agree not to misuse the service, attempt unauthorized access, upload malicious content, or use Prism in ways that violate applicable law or third-party rights.",
    },
    {
      title: "4. Data & privacy",
      body: "We process account information (email, profile details) and usage data to operate the service, improve reliability, and communicate with you about your account. Context you connect remains subject to your workspace policies.",
    },
    {
      title: "5. Early access",
      body: "Prism is in early access. Features may change, and availability is not guaranteed. We may suspend accounts that violate these terms.",
    },
    {
      title: "6. Consent",
      body: "By creating an account, you confirm the information you provide is accurate and you accept this agreement (version 2025-06-21).",
    },
  ],
} as const;
