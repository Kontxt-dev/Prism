"use client";

import Link from "next/link";
import dynamic from "next/dynamic";
import { motion } from "framer-motion";
import { ArrowRight, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { heroContent, siteConfig, stats } from "@/config/site";
import { HeroBackground } from "@/components/landing/hero-background";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { fadeUp, staggerContainer } from "@/lib/motion";

const HeroVisual = dynamic(
  () => import("@/components/landing/hero-visual").then((mod) => mod.HeroVisual),
  {
    ssr: false,
    loading: () => (
      <div className="h-[520px] w-[420px] rounded-[28px] border border-white/[0.08] bg-white/[0.02]" />
    ),
  },
);

export function HeroSection() {
  const [showVisual, setShowVisual] = useState(false);

  useEffect(() => {
    const idleWindow = window as Window & {
      requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    const idleId = typeof idleWindow.requestIdleCallback === "function"
      ? idleWindow.requestIdleCallback(() => setShowVisual(true), { timeout: 1200 })
      : window.setTimeout(() => setShowVisual(true), 600);

    return () => {
      if (typeof idleWindow.cancelIdleCallback === "function") {
        idleWindow.cancelIdleCallback(idleId);
      } else {
        window.clearTimeout(idleId);
      }
    };
  }, []);

  return (
    <section className="relative overflow-hidden pt-24 pb-12 lg:pt-32 lg:pb-16">
      <HeroBackground />

      <Container className="relative">
        <div className="grid items-center gap-16 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] lg:gap-20 xl:gap-24">
          <motion.div
            variants={staggerContainer}
            initial="hidden"
            animate="visible"
            className="max-w-2xl"
          >
            <motion.div variants={fadeUp} className="hero-eyebrow">
              <span className="hero-eyebrow-dot" />
              {heroContent.eyebrow}
            </motion.div>

            <motion.h1
              variants={fadeUp}
              className="heading-display mt-8 text-[2.75rem] leading-[0.95] sm:text-6xl lg:text-[4.25rem] xl:text-[4.75rem]"
            >
              {heroContent.headline.map((line, i) => (
                <span key={line} className="block">
                  {i === heroContent.headline.length - 1 ? (
                    <span className="text-gradient">{line}</span>
                  ) : (
                    line
                  )}
                </span>
              ))}
            </motion.h1>

            <motion.p variants={fadeUp} className="mt-7 max-w-xl text-lg leading-relaxed text-white/65 lg:text-xl">
              {heroContent.subheadline}
            </motion.p>

            <motion.div variants={fadeUp} className="mt-10 flex flex-wrap items-center gap-4">
              <Link href={siteConfig.waitlistPath}>
                <Button className="hero-cta-primary group h-12 px-6 text-[15px]">
                  {heroContent.primaryCta}
                  <ArrowRight
                    size={17}
                    className="transition-transform duration-300 group-hover:translate-x-0.5"
                  />
                </Button>
              </Link>
              <a href="#pipeline">
                <Button className="hero-cta-secondary h-12 px-6 text-[15px]">{heroContent.secondaryCta}</Button>
              </a>
            </motion.div>

            <motion.div variants={fadeUp} className="hero-stats mt-14">
              {stats.map((stat) => (
                <div key={stat.label} className="hero-stat">
                  <p className="font-display text-xl font-semibold tracking-tight text-white sm:text-2xl">
                    {stat.value}
                  </p>
                  <p className="mt-1.5 font-mono text-[10px] uppercase tracking-[0.16em] text-white/55">
                    {stat.label}
                  </p>
                </div>
              ))}
            </motion.div>
          </motion.div>

          <div className="relative flex justify-center lg:justify-end">
            <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
              <div className="h-[420px] w-[420px] rounded-full bg-[radial-gradient(circle,rgba(59,130,246,0.08)_0%,transparent_68%)] blur-2xl" />
            </div>
            {showVisual ? (
              <HeroVisual />
            ) : (
              <div className="h-[520px] w-[420px] rounded-[28px] border border-white/[0.08] bg-white/[0.02]" />
            )}
          </div>
        </div>

        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.9, duration: 1 }}
          className="mt-12 flex items-center justify-center gap-2 font-mono text-[10px] uppercase tracking-[0.22em] text-white/55"
        >
          <Sparkles size={11} className="text-kontxt-blue/50" />
          The continuum beneath every intelligence
        </motion.div>
      </Container>
    </section>
  );
}
