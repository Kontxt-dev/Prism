import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./node_modules/streamdown/dist/**/*.js",
  ],
  theme: {
    extend: {
      colors: {
        elevated: "rgb(var(--elevated) / <alpha-value>)",
        canvas: "rgb(var(--canvas) / <alpha-value>)",
        surface: "rgb(var(--surface) / <alpha-value>)",
        ink: {
          DEFAULT: "rgb(var(--ink) / <alpha-value>)",
          soft: "rgb(var(--ink-soft) / <alpha-value>)",
          muted: "rgb(var(--ink-muted) / <alpha-value>)",
          faint: "rgb(var(--ink-faint) / <alpha-value>)",
        },
        line: {
          DEFAULT: "rgb(var(--line) / <alpha-value>)",
          strong: "rgb(var(--line-strong) / <alpha-value>)",
        },
        brand: {
          DEFAULT: "rgb(var(--brand) / <alpha-value>)",
          mid: "rgb(var(--brand-mid) / <alpha-value>)",
          hover: "rgb(var(--brand-hover) / <alpha-value>)",
          soft: "rgb(var(--brand-soft) / <alpha-value>)",
          muted: "rgb(var(--brand-muted) / <alpha-value>)",
        },
        accent: {
          DEFAULT: "rgb(var(--accent) / <alpha-value>)",
          soft: "rgb(var(--accent-soft) / <alpha-value>)",
        },
        void: {
          DEFAULT: "#0A0F1A",
          50: "#F5F7FA",
          100: "#EBEEF4",
          200: "#E2E8F0",
        },
        // shadcn-style semantic tokens — required for Streamdown's compiled
        // components (bg-background, text-muted-foreground, border-border,
        // bg-primary, bg-sidebar, etc.); mapped onto this app's own design vars.
        background: "rgb(var(--canvas) / <alpha-value>)",
        foreground: "rgb(var(--ink) / <alpha-value>)",
        border: "rgb(var(--line) / <alpha-value>)",
        muted: {
          DEFAULT: "rgb(var(--elevated) / <alpha-value>)",
          foreground: "rgb(var(--ink-muted) / <alpha-value>)",
        },
        primary: {
          DEFAULT: "rgb(var(--brand) / <alpha-value>)",
          foreground: "rgb(var(--primary-foreground) / <alpha-value>)",
        },
        sidebar: "rgb(var(--sidebar-bg) / <alpha-value>)",
        kontxt: {
          navy: "#0F3A68",
          blue: "#1B5A96",
          lightBlue: "#3B82C4",
          accent: "#0D9488",
        },
        prism: {
          cyan: "#1B5A96",
          violet: "#0F3A68",
          magenta: "#0F3A68",
          blue: "#1B5A96",
        },
      },
      fontFamily: {
        sans: ["var(--font-geist-sans)", "system-ui", "sans-serif"],
        display: ["var(--font-display)", "var(--font-geist-sans)", "system-ui", "sans-serif"],
        mono: ["var(--font-geist-mono)", "ui-monospace", "monospace"],
      },
      fontSize: {
        "display-xl": ["2.5rem", { lineHeight: "1.12", letterSpacing: "-0.04em", fontWeight: "600" }],
        "display-lg": ["2rem", { lineHeight: "1.18", letterSpacing: "-0.035em", fontWeight: "600" }],
        "display-md": ["1.5rem", { lineHeight: "1.25", letterSpacing: "-0.03em", fontWeight: "600" }],
        "display-sm": ["1.25rem", { lineHeight: "1.3", letterSpacing: "-0.025em", fontWeight: "600" }],
      },
      borderRadius: {
        "2lg": "0.75rem",
        "2.5xl": "1.25rem",
        "3xl": "1.25rem",
        "4xl": "1.5rem",
      },
      transitionTimingFunction: {
        premium: "cubic-bezier(0.16, 1, 0.3, 1)",
      },
      boxShadow: {
        glass: "var(--shadow-glass)",
        "glass-lg": "var(--shadow-panel)",
        card: "var(--shadow-card)",
        "card-hover": "var(--shadow-card-hover)",
        panel: "var(--shadow-panel)",
        float: "var(--shadow-float)",
        focus: "0 0 0 3px rgb(var(--brand) / 0.28)",
        btn: "var(--shadow-btn)",
        soft: "var(--shadow-card)",
        glow: "0 0 36px rgb(var(--brand) / 0.28)",
      },
      backgroundImage: {
        "canvas-glow": "var(--bg-glow)",
        "auth-glow": "var(--bg-glow)",
        mesh: "var(--bg-mesh)",
        "grad-navy": "var(--grad-navy)",
        "grad-sky": "var(--grad-sky)",
        "grad-mint": "var(--grad-mint)",
        "grad-warm": "var(--grad-warm)",
        "grad-hero": "var(--bg-hero)",
        "grad-glass": "linear-gradient(155deg, rgb(var(--surface) / 0.9) 0%, rgb(var(--surface) / 0.65) 100%)",
      },
      animation: {
        shimmer: "shimmer 1.8s ease infinite",
        "slide-up": "slide-up 0.45s cubic-bezier(0.16,1,0.3,1) forwards",
        "fade-in": "fade-in 0.35s ease forwards",
      },
      keyframes: {
        shimmer: {
          "0%": { transform: "translateX(-150%)" },
          "100%": { transform: "translateX(150%)" },
        },
        "slide-up": {
          from: { opacity: "0", transform: "translateY(14px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "fade-in": {
          from: { opacity: "0" },
          to: { opacity: "1" },
        },
      },
      backdropBlur: {
        glass: "24px",
        "glass-lg": "40px",
      },
    },
  },
  plugins: [],
};

export default config;
