"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { flushSync } from "react-dom";

export type Theme = "light" | "dark";

type ThemeContextValue = {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
};

const ThemeContext = createContext<ThemeContextValue | null>(null);
const STORAGE_KEY = "kontxt_theme";

function applyTheme(theme: Theme) {
  const root = document.documentElement;
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
}

function readTheme(): Theme {
  if (typeof window === "undefined") return "light";
  const stored = window.localStorage.getItem(STORAGE_KEY);
  if (stored === "light" || stored === "dark") return stored;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function prefersReducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

type ViewTransition = { finished: Promise<void> };

function clearThemeMeta() {
  delete document.documentElement.dataset.themeTo;
}

function runWithThemeTransition(from: Theme, to: Theme, apply: () => void) {
  if (from === to) return;

  if (prefersReducedMotion()) {
    apply();
    return;
  }

  const root = document.documentElement;
  root.dataset.themeTo = to;

  const startVT = (
    document as Document & {
      startViewTransition?: (cb: () => void) => ViewTransition;
    }
  ).startViewTransition;

  if (typeof startVT === "function") {
    try {
      const transition = startVT.call(document, () => {
        flushSync(apply);
      });
      void transition.finished.finally(clearThemeMeta);
      return;
    } catch {
      /* fall through to veil */
    }
  }

  // Fallback veil: always darken first (never flash white), swap, then lift slowly.
  document.querySelectorAll(".theme-veil").forEach((n) => n.remove());

  const veil = document.createElement("div");
  veil.className = "theme-veil";
  veil.dataset.to = to;
  veil.setAttribute("aria-hidden", "true");
  document.body.appendChild(veil);

  const coverMs = to === "light" ? 200 : 140;
  const revealMs = to === "light" ? 560 : 400;

  requestAnimationFrame(() => {
    veil.classList.add("is-in");
    window.setTimeout(() => {
      apply();
      requestAnimationFrame(() => {
        veil.classList.remove("is-in");
        veil.classList.add("is-out");
        window.setTimeout(() => {
          veil.remove();
          clearThemeMeta();
        }, revealMs);
      });
    }, coverMs);
  });
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<Theme>("light");
  const themeRef = useRef<Theme>("light");
  const busyRef = useRef(false);

  useEffect(() => {
    const initial = readTheme();
    themeRef.current = initial;
    setThemeState(initial);
    applyTheme(initial);
  }, []);

  const setTheme = useCallback((next: Theme) => {
    if (busyRef.current) return;
    const current = themeRef.current;
    if (current === next) return;

    busyRef.current = true;
    runWithThemeTransition(current, next, () => {
      themeRef.current = next;
      setThemeState(next);
      applyTheme(next);
      window.localStorage.setItem(STORAGE_KEY, next);
    });

    window.setTimeout(() => {
      busyRef.current = false;
    }, 750);
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme(themeRef.current === "light" ? "dark" : "light");
  }, [setTheme]);

  const value = useMemo(
    () => ({ theme, setTheme, toggleTheme }),
    [theme, setTheme, toggleTheme],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used within ThemeProvider");
  return ctx;
}
