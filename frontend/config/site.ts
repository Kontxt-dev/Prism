export const siteConfig = {
  name: "Kontxt.dev",
  tagline: "Nothing starts from zero.",
  description:
    "The continuum beneath every intelligence. Kontxt.dev remembers everything across your entire dev stack—Jira, Sentry, Slack, logs, codebase, and more. Get one perfect prompt. Save 70% of your tokens. Ship faster.",
  /** Product app origin for metadata. Override with NEXT_PUBLIC_APP_URL if needed. */
  url: "http://localhost:3001",
  contactEmail: "contact@kontxt.co.in",
  marketingUrl: "https://www.kontxt.co.in",
  /** Optional Chrome Web Store listing URLs. Empty = show ZIP download instead. */
  chatgptExtensionStoreUrl: process.env.NEXT_PUBLIC_CHATGPT_EXTENSION_STORE_URL ?? "",
  claudeExtensionStoreUrl: process.env.NEXT_PUBLIC_CLAUDE_EXTENSION_STORE_URL ?? "",
} as const;

export const authContent = {
  termsVersion: "2025-06-21",
  termsTitle: "Kontxt.dev Terms of Service & Privacy Consent",
  termsSections: [
    {
      title: "1. Service description",
      body: "Kontxt.dev is a prompt orchestration platform that helps you gather context, scope changes, and export structured prompts to AI assistants you choose.",
    },
    {
      title: "2. Account & security",
      body: "You are responsible for keeping your login credentials secure. Do not share your password. Notify us promptly if you suspect unauthorized access to your account.",
    },
    {
      title: "3. Acceptable use",
      body: "You agree not to misuse the service, attempt unauthorized access, upload malicious content, or use Kontxt.dev in ways that violate applicable law or third-party rights.",
    },
    {
      title: "4. Data & privacy",
      body: "We process account information (email, profile details) and usage data to operate the service, improve reliability, and communicate with you about your account. Context you connect remains subject to your workspace policies.",
    },
    {
      title: "5. Early access",
      body: "Kontxt.dev is in early access. Features may change, and availability is not guaranteed. We may suspend accounts that violate these terms.",
    },
    {
      title: "6. Consent",
      body: "By creating an account, you confirm the information you provide is accurate and you accept this agreement (version 2025-06-21).",
    },
  ],
} as const;
