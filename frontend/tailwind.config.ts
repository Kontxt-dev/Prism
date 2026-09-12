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
        "surface-card": "rgb(var(--surface-card) / <alpha-value>)",
        "surface-panel": "rgb(var(--surface-panel) / <alpha-value>)",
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
          cyan: "rgb(var(--accent-cyan) / <alpha-value>)",
          "cyan-soft": "rgb(var(--accent-cyan-soft) / <alpha-value>)",
          amber: "rgb(var(--accent-amber) / <alpha-value>)",
          "amber-soft": "rgb(var(--accent-amber-soft) / <alpha-value>)",
          rose: "rgb(var(--accent-rose) / <alpha-value>)",
          "rose-soft": "rgb(var(--accent-rose-soft) / <alpha-value>)",
          purple: "rgb(var(--accent-purple) / <alpha-value>)",
          "purple-soft": "rgb(var(--accent-purple-soft) / <alpha-value>)",
        },
        void: {
          DEFAULT: "#0A0F1A",
          50: "#F5F7FA",
          100: "#EBEEF4",
          200: "#E2E8F0",
        },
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
        sans: ["var(--font-geist-sans)", "Inter", "system-ui", "sans-serif"],
        display: [
          "var(--font-display, var(--font-geist-sans))",
          "Inter",
          "system-ui",
          "sans-serif",
        ],
        mono: ["var(--font-geist-mono)", "JetBrains Mono", "ui-monospace", "monospace"],
      },
      fontSize: {
        "display-xxl": ["4.5rem", { lineHeight: "1.05", letterSpacing: "-0.04em", fontWeight: "600" }],
        "display-xl": ["4rem", { lineHeight: "1.08", letterSpacing: "-0.035em", fontWeight: "600" }],
        "display-lg": ["2.5rem", { lineHeight: "1.12", letterSpacing: "-0.03em", fontWeight: "500" }],
        "display-md": ["2rem", { lineHeight: "1.18", letterSpacing: "-0.028em", fontWeight: "500" }],
        "display-sm": ["1.5rem", { lineHeight: "1.25", letterSpacing: "-0.02em", fontWeight: "500" }],
      },
      borderRadius: {
        xl: "14px",
        "2lg": "0.625rem",
        "2.5xl": "1rem",
        "3xl": "1.25rem",
        "4xl": "1.5rem",
        premium: "10px",
      },
      transitionDuration: {
        250: "250ms",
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
        /* Linear-style indigo focus ring @ ~50% */
        focus: "0 0 0 2px rgb(var(--canvas)), 0 0 0 4px rgb(var(--brand) / 0.5)",
        btn: "var(--shadow-btn)",
        "btn-white": "var(--shadow-btn-white)",
        soft: "var(--shadow-card)",
        glow: "var(--shadow-glow)",
      },
      backgroundImage: {
        "canvas-glow": "var(--bg-glow)",
        "auth-glow": "var(--bg-glow)",
        mesh: "var(--bg-mesh)",
        "grad-navy": "var(--grad-navy)",
        "grad-brand": "var(--grad-brand)",
        "grad-brand-hover": "var(--grad-brand-hover)",
        "grad-sky": "var(--grad-sky)",
        "grad-mint": "var(--grad-mint)",
        "grad-warm": "var(--grad-warm)",
        "grad-white": "var(--grad-white)",
        "grad-hero": "var(--bg-hero)",
        "grad-glass": "linear-gradient(155deg, rgb(var(--surface) / 0.9) 0%, rgb(var(--surface) / 0.65) 100%)",
      },
      animation: {
        shimmer: "shimmer 1.8s ease infinite",
        "slide-up": "slide-up 0.45s cubic-bezier(0.16,1,0.3,1) forwards",
        "fade-in": "fade-in 0.35s ease forwards",
        "glow-pulse": "glow-pulse 2.4s ease-in-out infinite",
        "text-shimmer": "text-shimmer 2.2s linear infinite",
        indeterminate: "indeterminate 1.5s cubic-bezier(0.4,0,0.2,1) infinite",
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
        "glow-pulse": {
          "0%, 100%": { opacity: "0.4" },
          "50%": { opacity: "0.75" },
        },
        "text-shimmer": {
          "0%": { backgroundPosition: "200% 0" },
          "100%": { backgroundPosition: "-200% 0" },
        },
        indeterminate: {
          "0%": { transform: "translateX(-100%) scaleX(0.5)" },
          "50%": { transform: "translateX(30%) scaleX(0.7)" },
          "100%": { transform: "translateX(120%) scaleX(0.5)" },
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
