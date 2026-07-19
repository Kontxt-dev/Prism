export const siteConfig = {
  name: "Kontxt",
  tagline: "Nothing starts from zero.",
  description:
    "The continuum beneath every intelligence. Kontxt remembers everything across your entire dev stack—Jira, Sentry, Slack, logs, codebase, and more. Get one perfect prompt. Save 70% of your tokens. Ship faster.",
  url: "https://www.kontxt.co.in",
  contactEmail: "contact@kontxt.co.in",
  waitlistPath: "/waitlist",
} as const;

export const navLinks = [
  { label: "Features", href: "#features" },
  { label: "Platform", href: "#platform" },
  { label: "Pipeline", href: "#pipeline" },
  { label: "Integrations", href: "#integrations" },
] as const;

export const heroContent = {
  eyebrow: "Prompt orchestration platform",
  headline: ["Nothing starts", "from zero."],
  subheadline:
    "The continuum beneath every intelligence. Kontxt is the brain that remembers everything—your codebase, Jira tickets, Sentry errors, Slack threads, logs, and every dev tool you use. Stop wasting tokens digging around. Get one perfect prompt. Ship faster.",
  primaryCta: "Get early access",
  secondaryCta: "See how it works",
} as const;

export const heroWorkflow = {
  contextLabel: "Sources monitored 24/7",
  contextSources: [
    { label: "Codebase", detail: "Structure & history" },
    { label: "Jira & Linear", detail: "Tickets & sprints" },
    { label: "Sentry", detail: "Errors & traces" },
    { label: "Slack", detail: "Team context" },
  ],
  taskExample: "Fix auth timeout error from Sentry — user impact: 50+ sessions",
  processLabel: "Kontxt connects the dots",
  processSteps: ["Find error", "Link code", "Scope fix"],
  promptExample:
    "Fix auth token timeout in auth/session.py causing 50+ failed sessions. Error occurs after 15min idle. Related PR #847 changed timeout logic. Scope: single file, maintain existing refresh flow, add tests.",
  exportLabel: "One prompt → Cursor, Claude, GPT",
  exportTargets: ["Cursor", "Claude", "GPT", "Copilot"],
} as const;

export const stats = [
  { value: "70%", label: "Fewer tokens wasted" },
  { value: "10x", label: "Faster context gathering" },
  { value: "1 prompt", label: "Instead of dozens" },
  { value: "Any AI", label: "Cursor, Claude, GPT" },
] as const;

export const features = [
  {
    title: "Universal memory",
    description:
      "Remembers everything across your entire dev stack—codebase, Jira, Sentry, Slack, logs, metrics. The brain behind your AI assistants.",
    accent: "cyan",
  },
  {
    title: "Token savings",
    description:
      "Stop wasting tokens on research prompts. Kontxt gathers context from all your tools and delivers one optimized prompt. Save 70% on AI costs.",
    accent: "violet",
  },
  {
    title: "Time savings",
    description:
      "No more jumping between Jira, Sentry, Slack, Prometheus, Grafana. No more asking AI dozens of questions to understand. One prompt. Done.",
    accent: "magenta",
  },
  {
    title: "Scope intelligence",
    description:
      "Understands your requirement, pulls relevant context, and sets boundaries. AI assistants stay focused—no unnecessary rewrites.",
    accent: "blue",
  },
  {
    title: "Cross-tool context",
    description:
      "Connects the dots across your entire stack. Links errors to code changes, tickets to PRs, logs to metrics. The full picture, instantly.",
    accent: "cyan",
  },
  {
    title: "Universal export",
    description:
      "One perfect prompt for any AI tool. Paste into Cursor, Claude, GPT, or Copilot. Kontxt does the thinking—your AI does the coding.",
    accent: "violet",
  },
] as const;

export const bentoContent = {
  eyebrow: "Platform",
  title: "One brain. Your entire engineering context.",
  description:
    "Kontxt connects your tools, remembers what matters, and turns scattered signals into one scoped prompt for any AI assistant.",
} as const;

export const bentoSources = [
  { label: "Jira", detail: "Tickets & sprints" },
  { label: "Sentry", detail: "Errors & traces" },
  { label: "Slack", detail: "Team decisions" },
  { label: "GitHub", detail: "PRs & diffs" },
  { label: "Grafana", detail: "Metrics & alerts" },
  { label: "Logs", detail: "Runtime signals" },
] as const;

export const bentoFlow = [
  { label: "Sentry alert", value: "500 errors in checkout flow" },
  { label: "Linked PR", value: "#847 — auth timeout regression" },
  { label: "Scoped files", value: "auth/session.py" },
  { label: "Output", value: "One prompt, ready to paste" },
] as const;

export const bentoPromptPreview =
  "Fix auth token timeout in auth/session.py. Error after 15min idle, 50+ failed sessions. Related PR #847. Scope: single file, maintain refresh flow, add tests." as const;

export const bentoStats = [
  { value: "70%", label: "Fewer tokens" },
  { value: "10x", label: "Faster context" },
] as const;

export const bentoExportTargets = ["Cursor", "Claude", "GPT", "Copilot"] as const;

export const pipelineSteps = [
  { step: "01", title: "Listen everywhere", detail: "Jira, Sentry, Slack, logs, codebase" },
  { step: "02", title: "Connect the dots", detail: "Links errors, tickets, changes" },
  { step: "03", title: "Understand intent", detail: "What needs to be done, why" },
  { step: "04", title: "Gather context", detail: "Relevant code, history, patterns" },
  { step: "05", title: "Set boundaries", detail: "Scope limits, no over-engineering" },
  { step: "06", title: "One prompt", detail: "Ready for Cursor, Claude, GPT" },
] as const;

export const integrationGroups = [
  {
    label: "Export to",
    title: "AI assistants",
    lead: "One optimized prompt for any AI tool you use. Stop rewriting context. Stop wasting tokens. Paste and ship.",
    items: [
      {
        name: "Cursor",
        detail: "Perfect prompts with file scope, context, and boundaries. Ready for agents or chat.",
        status: "ready" as const,
      },
      {
        name: "Claude",
        detail: "Structured context for reasoning and review. All the details, zero fluff.",
        status: "ready" as const,
      },
      {
        name: "ChatGPT",
        detail: "Rich context for research and problem-solving. Better answers with full stack visibility.",
        status: "ready" as const,
      },
      {
        name: "GitHub Copilot",
        detail: "File-scoped instructions that fit your patterns. Context-aware completions.",
        status: "ready" as const,
      },
      {
        name: "OpenAI Codex",
        detail: "Code generation with full context. Understands your architecture and patterns.",
        status: "ready" as const,
      },
      {
        name: "Ollama & Local",
        detail: "Same orchestration for local models. Privacy-first, context-rich prompts.",
        status: "ready" as const,
      },
      {
        name: "More coming",
        detail: "Any OpenAI-compatible endpoint. Your internal model gateways.",
        status: "soon" as const,
      },
    ],
  },
  {
    label: "Context from",
    title: "Dev tool sources",
    lead: "Kontxt connects to your entire stack. No more jumping between tools. No more digging around. Everything in one place.",
    items: [
      {
        name: "Codebase & Git",
        detail: "Structure, dependencies, history, PRs, diffs. Understands what changed and why.",
        status: "ready" as const,
      },
      {
        name: "Error monitoring",
        detail: "Sentry, Datadog, Rollbar. Stack traces, trends, user impact. Linked to code.",
        status: "ready" as const,
      },
      {
        name: "Issue trackers",
        detail: "Jira, Linear, GitHub Issues. Requirements, acceptance criteria, sprint context.",
        status: "soon" as const,
      },
      {
        name: "Team chat",
        detail: "Slack, Teams, Discord. Conversations, decisions, context from discussions.",
        status: "soon" as const,
      },
      {
        name: "Metrics & logs",
        detail: "Prometheus, Grafana, Elasticsearch. Performance data, anomalies, patterns.",
        status: "soon" as const,
      },
      {
        name: "CI/CD & Custom",
        detail: "Build failures, test output, deployments. Plus any custom tool via MCP.",
        status: "soon" as const,
      },
    ],
  },
] as const;

export const integrationsContent = {
  eyebrow: "Integrations",
  title: "Built to connect — not lock you in",
  description:
    "Connects to your entire dev stack. Remembers everything. Exports to any AI tool. Stop wasting time and tokens jumping between platforms.",
  centerMotto: "Kontxt remembers. Your AI executes.",
} as const;

export const ctaContent = {
  eyebrow: "Stop wasting tokens. Stop wasting time.",
  title: "Nothing starts from zero.",
  description:
    "The continuum beneath every intelligence. Kontxt remembers everything across your stack. One perfect prompt. 70% fewer tokens. 10x faster. Ship with any AI tool you choose.",
  primary: "Join the waitlist",
} as const;

export const waitlistContent = {
  title: "Join the waitlist",
  subtitle:
    "Kontxt is in private development. Leave your details and we'll reach out when early access opens.",
  successTitle: "You're on the list",
  successMessage:
    "Thanks for your interest. We'll email you at the address you provided when early access is ready.",
  fields: {
    name: "Full name",
    email: "Work email",
    company: "Company",
    teamSize: "Team size",
    aiTool: "Primary AI coding tool",
    challenge: "Biggest context problem today",
  },
  teamSizeOptions: ["Just me", "2–10", "11–50", "51–200", "200+"],
  aiToolOptions: ["Cursor", "Claude", "GitHub Copilot", "ChatGPT", "Codex", "Other"],
  submit: "Join the waitlist",
  privacyNote: "We'll only use your email to contact you about Kontxt early access.",
} as const;

export const authContent = {
  termsVersion: "2025-06-21",
  termsTitle: "Kontxt Terms of Service & Privacy Consent",
  termsSections: [
    {
      title: "1. Service description",
      body: "Kontxt is a prompt orchestration platform that helps you gather context, scope changes, and export structured prompts to AI assistants you choose.",
    },
    {
      title: "2. Account & security",
      body: "You are responsible for keeping your login credentials secure. Do not share your password. Notify us promptly if you suspect unauthorized access to your account.",
    },
    {
      title: "3. Acceptable use",
      body: "You agree not to misuse the service, attempt unauthorized access, upload malicious content, or use Kontxt in ways that violate applicable law or third-party rights.",
    },
    {
      title: "4. Data & privacy",
      body: "We process account information (email, profile details) and usage data to operate the service, improve reliability, and communicate with you about your account. Context you connect remains subject to your workspace policies.",
    },
    {
      title: "5. Early access",
      body: "Kontxt is in early access. Features may change, and availability is not guaranteed. We may suspend accounts that violate these terms.",
    },
    {
      title: "6. Consent",
      body: "By creating an account, you confirm the information you provide is accurate and you accept this agreement (version 2025-06-21).",
    },
  ],
} as const;

export const problemPoints = [
  {
    title: "Too many tools, scattered context",
    description:
      "Jira for tickets, Sentry for errors, Slack for discussions, Grafana for metrics. You spend hours jumping between tools just to understand what needs to be done.",
    impact: "8–10 hours/week · 2–3 hours/day per developer",
  },
  {
    title: "Token waste on research prompts",
    description:
      "Ask AI to find the error. Ask it to check related code. Ask it to review PRs. Ask it to understand requirements. Dozens of prompts before you even start building.",
    impact: "70% of tokens wasted on context gathering",
  },
  {
    title: "AI lacks full picture",
    description:
      "Your AI assistant doesn't know about the Sentry error, the Jira ticket discussion, the Slack decision, or the related PR. You have to explain everything manually.",
    impact: "Incomplete context = wrong solutions",
  },
  {
    title: "Context switching kills flow",
    description:
      "Get requirement from Jira, check error in Sentry, discuss in Slack, review code in GitHub, check logs in Grafana. By the time you're ready, you've lost your focus.",
    impact: "Average 23 minutes to regain deep focus",
  },
] as const;

export const useCases = [
  {
    category: "Bug Fixes",
    scenario: "Sentry alert: 500 errors in checkout",
    withoutKontxt: [
      "Check Sentry for stack trace (5 min)",
      "Find related code in repo (10 min)",
      "Check recent PRs that might have caused it (10 min)",
      "Ask AI multiple questions to understand (15 min)",
      "Finally get a prompt to fix (5 min)",
      "Total: 45 minutes + 30+ AI prompts",
    ],
    withKontxt: [
      "Kontxt sees Sentry alert",
      "Links to code and recent PR #847",
      "Generates one prompt with full context",
      "Total: 2 minutes + 1 AI prompt",
    ],
    savings: "43 minutes saved, 95% fewer prompts",
  },
  {
    category: "New Features",
    scenario: "Jira: Add OAuth login support",
    withoutKontxt: [
      "Read Jira ticket and comments (10 min)",
      "Review existing auth code (15 min)",
      "Check Slack discussions about auth (10 min)",
      "Ask AI about architecture (10 prompts)",
      "Ask AI about best practices (8 prompts)",
      "Finally get implementation plan (10 min)",
      "Total: 55 minutes + 20+ AI prompts",
    ],
    withKontxt: [
      "Kontxt reads Jira ticket + comments",
      "Analyzes existing auth code",
      "Pulls relevant Slack context",
      "Generates scoped implementation prompt",
      "Total: 3 minutes + 1 AI prompt",
    ],
    savings: "52 minutes saved, 95% fewer prompts",
  },
  {
    category: "Performance Issues",
    scenario: "API response time degraded",
    withoutKontxt: [
      "Check Grafana for metrics (8 min)",
      "Review recent deployments (10 min)",
      "Check logs for patterns (15 min)",
      "Review related code (15 min)",
      "Ask AI to analyze (12 prompts)",
      "Total: 48 minutes + 15+ AI prompts",
    ],
    withKontxt: [
      "Kontxt monitors Grafana alerts",
      "Correlates with recent deployment",
      "Links to code changes and logs",
      "Generates optimization prompt",
      "Total: 2 minutes + 1 AI prompt",
    ],
    savings: "46 minutes saved, 93% fewer prompts",
  },
] as const;

export const benefits = [
  {
    stat: "70%",
    label: "Fewer tokens wasted",
    description: "No more dozens of research prompts. One optimized prompt with all context.",
  },
  {
    stat: "10x",
    label: "Faster context gathering",
    description: "2-3 minutes instead of 45+ minutes jumping between tools and asking AI questions.",
  },
  {
    stat: "$5K-15K",
    label: "Saved per developer/year",
    description: "Token costs + developer time savings. ROI in the first month.",
  },
  {
    stat: "Any AI",
    label: "Works with your tools",
    description: "Cursor, Claude, GPT, Copilot, Codex, or any AI tool. Switch anytime.",
  },
] as const;
