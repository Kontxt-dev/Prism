"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { ArrowRight, Sparkles } from "lucide-react";
import { heroContent, stats } from "@/config/site";
import { HeroBackground } from "@/components/landing/hero-background";
import { HeroVisual } from "@/components/landing/hero-visual";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { fadeUp, staggerContainer } from "@/lib/motion";

export function HeroSection() {
  return (
    <section className="relative min-h-[calc(100vh-4rem)] overflow-hidden pt-28 pb-24 lg:pt-36 lg:pb-32">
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

            <motion.p variants={fadeUp} className="mt-7 max-w-xl text-lg leading-relaxed text-white/50 lg:text-xl">
              {heroContent.subheadline}
            </motion.p>

            <motion.div variants={fadeUp} className="mt-10 flex flex-wrap items-center gap-4">
              <Link href="/signup">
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
              {stats.map((stat, i) => (
                <div key={stat.label} className="hero-stat">
                  {i > 0 && <div className="hero-stat-divider hidden sm:block" />}
                  <div className="min-w-0">
                    <p className="font-display text-xl font-semibold tracking-tight text-white sm:text-2xl">
                      {stat.value}
                    </p>
                    <p className="mt-1.5 font-mono text-[10px] uppercase tracking-[0.16em] text-white/32">
                      {stat.label}
                    </p>
                  </div>
                </div>
              ))}
            </motion.div>
          </motion.div>

          <div className="relative flex justify-center lg:justify-end">
            <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
              <div className="h-[420px] w-[420px] rounded-full bg-[radial-gradient(circle,rgba(34,211,238,0.08)_0%,transparent_68%)] blur-2xl" />
            </div>
            <HeroVisual />
          </div>
        </div>

        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.9, duration: 1 }}
          className="mt-20 flex items-center justify-center gap-2 font-mono text-[10px] uppercase tracking-[0.22em] text-white/25"
        >
          <Sparkles size={11} className="text-prism-cyan/50" />
          Orchestration layer for modern engineering teams
        </motion.div>
      </Container>
    </section>
  );
}
