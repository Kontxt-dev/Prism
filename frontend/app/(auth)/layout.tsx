"use client";

import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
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

const formTransition = {
  duration: 0.4,
  ease: panelEase,
};

function useIsDesktop() {
  const [isDesktop, setIsDesktop] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const sync = () => setIsDesktop(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  return isDesktop;
}

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isSignup = pathname?.startsWith("/signup") ?? false;
  const reduceMotion = useReducedMotion();
  const isDesktop = useIsDesktop();
  const slide = isDesktop && !reduceMotion;

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-[#060D17] px-4 py-8 sm:px-6 sm:py-10">
      <div className="pointer-events-none absolute inset-0 z-0">
        <Aurora colorStops={AUTH_AURORA_STOPS} blend={0.5} amplitude={1.0} speed={0.5} />
      </div>

      <AuthThemeButton />

      {/*
        Form stays in-flow (grid) so content drives card height like before.
        Brand is absolutely positioned and slides over the empty column.
      */}
      <div className="relative z-10 grid w-full max-w-[1040px] overflow-hidden rounded-[28px] border border-line bg-surface shadow-panel lg:grid-cols-2 lg:rounded-[40px] lg:bg-transparent">
        <motion.section
          layout={slide}
          transition={panelTransition}
          className={cn(
            "relative z-10 flex flex-col justify-center bg-surface px-7 py-10 sm:px-12 sm:py-14 lg:px-14 xl:px-16",
            isSignup ? "lg:col-start-1" : "lg:col-start-2",
            "lg:row-start-1",
          )}
        >
          <div className="mx-auto w-full max-w-[380px]">
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={pathname}
                initial={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={reduceMotion ? { opacity: 0 } : { opacity: 0, y: -8 }}
                transition={{
                  ...formTransition,
                  delay: reduceMotion ? 0 : slide ? 0.18 : 0,
                }}
              >
                {children}
              </motion.div>
            </AnimatePresence>
          </div>
        </motion.section>

        {/* Keeps original brand column min-height when form is shorter */}
        <div
          aria-hidden
          className="pointer-events-none invisible hidden min-h-[560px] lg:col-span-2 lg:row-start-1 lg:block"
        />

        <motion.div
          initial={false}
          animate={slide ? { left: isSignup ? "50%" : "0%" } : undefined}
          transition={panelTransition}
          className={cn(
            "absolute inset-y-0 z-0 hidden w-1/2 p-3 lg:block",
            isSignup ? "left-1/2" : "left-0",
          )}
        >
          <div className="h-full min-h-[536px] overflow-hidden rounded-[24px] shadow-[0_0_0_100vmax_rgb(var(--surface))] lg:rounded-[28px]">
            <AuthBrandPanel className="rounded-[24px] lg:rounded-[28px]" />
          </div>
        </motion.div>
      </div>
    </div>
  );
}
