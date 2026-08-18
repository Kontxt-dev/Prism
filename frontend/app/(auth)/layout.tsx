"use client";

import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AUTH_AURORA_STOPS,
  AuthBrandPanel,
} from "@/components/auth/auth-brand-panel";
import { AuthThemeButton } from "@/components/auth/auth-shell";
import { cn } from "@/lib/utils";

const Aurora = dynamic(() => import("@/components/ui/aurora"), { ssr: false });

const panelEase = [0.22, 1, 0.36, 1] as [number, number, number, number];

const panelTransition = {
  duration: 0.85,
  ease: panelEase,
};

const FORM_REVEAL_DELAY = 0.32;
const PAD = 12;
const GAP = 12;

/** Split + brand slide only on large desktops (not iPad Pro ~1024px) */
const DESKTOP_MQ = "(min-width: 1280px)";

function useDesktopSlide() {
  const reduceMotion = useReducedMotion();
  const [isDesktop, setIsDesktop] = useState(false);
  const [transitionsReady, setTransitionsReady] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia(DESKTOP_MQ);
    setIsDesktop(mq.matches);

    const onChange = (e: MediaQueryListEvent) => setIsDesktop(e.matches);
    mq.addEventListener("change", onChange);

    const id = window.setTimeout(() => setTransitionsReady(true), 40);

    return () => {
      mq.removeEventListener("change", onChange);
      window.clearTimeout(id);
    };
  }, []);

  const slide = isDesktop && !reduceMotion;
  const animatePanel = slide && transitionsReady;

  return { slide, animatePanel, reduceMotion };
}

function useBrandMetrics(shellRef: React.RefObject<HTMLDivElement | null>) {
  const [metrics, setMetrics] = useState({ width: 0, travel: 0 });

  useEffect(() => {
    const el = shellRef.current;
    if (!el) return;

    const measure = () => {
      const w = el.clientWidth;
      const brandW = (w - PAD * 2 - GAP) / 2;
      setMetrics({ width: brandW, travel: brandW + GAP });
    };

    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [shellRef]);

  return metrics;
}

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isSignup = pathname?.startsWith("/signup") ?? false;
  const { slide, animatePanel, reduceMotion } = useDesktopSlide();
  const shellRef = useRef<HTMLDivElement>(null);
  const { width: brandW, travel } = useBrandMetrics(shellRef);

  return (
    <div className="relative flex min-h-dvh items-center justify-center overflow-x-hidden overflow-y-auto bg-[#060D17] px-3 py-6 sm:px-6 sm:py-8 xl:px-8 xl:py-10">
      <div className="pointer-events-none absolute inset-0 z-0">
        <Aurora colorStops={AUTH_AURORA_STOPS} blend={0.5} amplitude={1.0} speed={0.5} />
      </div>

      <AuthThemeButton
        className="absolute right-4 top-4 z-30 flex h-10 w-10 items-center justify-center rounded-2xl border border-white/15 bg-white/10 text-white/85 shadow-card backdrop-blur-md transition hover:bg-white/15 hover:text-white sm:right-5 sm:top-5"
      />

      {/*
        < xl (phones, tablets, iPad Pro): form-only card — brand hidden.
        xl+ (≥1280px): split shell with sliding brand card.
      */}
      <div
        ref={shellRef}
        className={cn(
          "relative z-10 w-full overflow-hidden rounded-[22px] border border-line bg-surface shadow-panel",
          "max-w-[420px] sm:max-w-[440px] sm:rounded-[28px] md:max-w-[480px]",
          "xl:h-[min(680px,calc(100dvh-4rem))] xl:w-[min(1040px,calc(100vw-4rem))] xl:max-w-[1040px] xl:rounded-[40px]",
        )}
      >
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 hidden rounded-[40px] bg-surface xl:block"
        />

        <section
          className={cn(
            "relative z-10 flex flex-col justify-center bg-surface",
            "px-5 py-8 sm:px-8 sm:py-10",
            "xl:absolute xl:inset-y-0 xl:w-1/2 xl:overflow-y-auto xl:px-14 xl:py-14",
            isSignup ? "xl:left-0" : "xl:left-1/2",
          )}
        >
          <div className="mx-auto w-full max-w-[380px]">
            <AnimatePresence mode="sync" initial={false}>
              <motion.div
                key={pathname}
                initial={
                  reduceMotion
                    ? { opacity: 0 }
                    : {
                        opacity: 0,
                        filter: "blur(12px)",
                        x: slide ? (isSignup ? -12 : 12) : 0,
                        y: slide ? 0 : 8,
                      }
                }
                animate={{
                  opacity: 1,
                  filter: "blur(0px)",
                  x: 0,
                  y: 0,
                }}
                exit={{
                  opacity: 0,
                  transition: { duration: 0 },
                }}
                transition={{
                  duration: slide ? 0.5 : 0.32,
                  ease: panelEase,
                  delay: reduceMotion ? 0 : slide ? FORM_REVEAL_DELAY : 0,
                }}
              >
                {children}
              </motion.div>
            </AnimatePresence>
          </div>
        </section>

        {/* Brand card — desktop only (xl+) */}
        <motion.div
          initial={false}
          animate={{ x: isSignup ? travel : 0 }}
          transition={animatePanel ? panelTransition : { duration: 0 }}
          style={brandW > 0 ? { width: brandW } : { width: "calc(50% - 1.5rem)" }}
          className="absolute bottom-3 left-3 top-3 z-20 hidden will-change-transform xl:block"
        >
          <div className="relative h-full overflow-hidden rounded-[24px] bg-[#060D17] xl:rounded-[28px]">
            <div className="pointer-events-none absolute inset-0">
              <Aurora
                colorStops={AUTH_AURORA_STOPS}
                blend={0.5}
                amplitude={1.0}
                speed={0.5}
              />
            </div>
            <div className="absolute inset-0 bg-[#060D17]/25" />
            <AuthBrandPanel className="relative z-10 h-full min-h-0 rounded-[24px] xl:rounded-[28px]" />
          </div>
        </motion.div>
      </div>
    </div>
  );
}
