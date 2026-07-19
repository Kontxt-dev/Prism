import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        void: { DEFAULT: "#030303", 50: "#0a0a0a", 100: "#111111", 200: "#181818" },
        kontxt: { 
          navy: "#1e3a8a", 
          blue: "#3b82f6", 
          lightBlue: "#60a5fa", 
          accent: "#93c5fd" 
        },
        prism: { cyan: "#22d3ee", violet: "#a78bfa", magenta: "#f472b6", blue: "#60a5fa" },
      },
      fontFamily: {
        sans: ["var(--font-body)", "system-ui", "sans-serif"],
        display: ["var(--font-display)", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "monospace"],
      },
      transitionTimingFunction: { premium: "cubic-bezier(0.16, 1, 0.3, 1)" },
      backgroundImage: {
        "gradient-radial": "radial-gradient(var(--tw-gradient-stops))",
        "gradient-conic": "conic-gradient(var(--tw-gradient-stops))",
      },
      animation: {
        shimmer: "shimmer 1.8s ease infinite",
        "pulse-ring": "pulse-ring 2s ease-in-out infinite",
        "pulse-ring-fast": "pulse-ring 1.2s ease-in-out infinite",
        "slide-up": "slide-up 0.35s cubic-bezier(0.16,1,0.3,1) forwards",
        "fade-in": "fade-in 0.25s ease forwards",
        "spin-slow": "spin 3s linear infinite",
        float: "float 3.5s ease-in-out infinite",
        "gradient-shift": "gradient-shift 4s ease infinite",
        "bounce-subtle": "bounce-subtle 2s ease-in-out infinite",
      },
      keyframes: {
        shimmer: {
          "0%": { transform: "translateX(-150%)" },
          "100%": { transform: "translateX(150%)" },
        },
        "pulse-ring": {
          "0%, 100%": { boxShadow: "0 0 0 0 rgba(59,130,246,0.5)" },
          "50%": { boxShadow: "0 0 0 6px rgba(59,130,246,0)" },
        },
        "slide-up": {
          from: { opacity: "0", transform: "translateY(14px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "fade-in": {
          from: { opacity: "0" },
          to: { opacity: "1" },
        },
        float: {
          "0%, 100%": { transform: "translateY(0px)" },
          "50%": { transform: "translateY(-5px)" },
        },
        "gradient-shift": {
          "0%, 100%": { backgroundPosition: "0% 50%" },
          "50%": { backgroundPosition: "100% 50%" },
        },
        "bounce-subtle": {
          "0%, 100%": { transform: "translateY(0)" },
          "50%": { transform: "translateY(-3px)" },
        },
      },
      boxShadow: {
        "glow-cyan": "0 0 16px rgba(59,130,246,0.35), 0 0 48px rgba(59,130,246,0.12)",
        "glow-violet": "0 0 16px rgba(167,139,250,0.35), 0 0 48px rgba(167,139,250,0.12)",
        "glow-emerald": "0 0 16px rgba(52,211,153,0.35), 0 0 48px rgba(52,211,153,0.12)",
        "glow-sm-cyan": "0 0 8px rgba(59,130,246,0.4)",
        "glow-sm-emerald": "0 0 8px rgba(52,211,153,0.4)",
        card: "0 4px 24px rgba(0,0,0,0.4), inset 0 1px 0 rgba(255,255,255,0.06)",
        "card-hover": "0 8px 40px rgba(0,0,0,0.5), inset 0 1px 0 rgba(255,255,255,0.08), 0 0 48px rgba(59,130,246,0.04)",
        "inner-glow": "inset 0 1px 0 rgba(255,255,255,0.1)",
      },
    },
  },
  plugins: [],
};

export default config;
