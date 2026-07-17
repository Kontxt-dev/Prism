"use client";

import { motion } from "framer-motion";
import { ArrowRight, Check, Sparkles } from "lucide-react";
import Image from "next/image";
import {
  bentoContent,
  bentoExportTargets,
  bentoFlow,
  bentoPromptPreview,
  bentoSources,
  bentoStats,
  siteConfig,
} from "@/config/site";
import { Container } from "@/components/ui/container";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp, staggerContainer } from "@/lib/motion";
import { cn } from "@/lib/utils";

function BentoShell({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "group relative h-full overflow-hidden rounded-2xl border border-white/[0.08] bg-gradient-to-br from-white/[0.05] to-transparent backdrop-blur-xl transition-colors duration-300 hover:border-white/[0.12]",
        className,
      )}
    >
      <div className="absolute inset-0 bg-gradient-to-br from-kontxt-blue/[0.02] to-transparent opacity-0 transition-opacity duration-300 group-hover:opacity-100" />
      <div className="relative flex h-full flex-col">{children}</div>
    </div>
  );
}

function MemoryTile() {
  return (
    <BentoShell className="min-h-[320px] lg:min-h-0">
      <div className="flex flex-1 flex-col p-6 lg:p-8">
        <div className="mb-6 flex items-start justify-between gap-4">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-kontxt-blue/70">
              Universal memory
            </p>
            <h3 className="mt-2 font-display text-xl font-semibold tracking-tight text-white lg:text-2xl">
              Everything your stack knows, in one place
            </h3>
          </div>
          <div className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-xl border border-white/10 bg-white">
            <Image src="/logo.png" alt={siteConfig.name} width={44} height={44} className="h-full w-full object-cover" />
          </div>
        </div>

        <div className="grid flex-1 grid-cols-2 gap-2 sm:grid-cols-3">
          {bentoSources.map((source) => (
            <div
              key={source.label}
              className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-3 transition-colors duration-300 group-hover:border-white/[0.09] group-hover:bg-white/[0.03]"
            >
              <p className="font-mono text-[10px] uppercase tracking-wider text-kontxt-blue/80">{source.label}</p>
              <p className="mt-1 text-xs leading-relaxed text-white/65">{source.detail}</p>
            </div>
          ))}
        </div>

        <p className="mt-5 text-sm leading-relaxed text-white/60">
          No more tab-hopping. Kontxt listens across your stack and keeps context connected.
        </p>
      </div>
    </BentoShell>
  );
}

function StatTile({ value, label }: { value: string; label: string }) {
  return (
    <BentoShell>
      <div className="flex h-full min-h-[140px] flex-col justify-between p-6">
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-white/60">{label}</p>
        <p className="font-display text-4xl font-bold tracking-tight text-gradient">{value}</p>
      </div>
    </BentoShell>
  );
}

function ScopeTile() {
  const constraints = ["â‰¤ 3 files", "No rewrites", "Existing patterns", "Add tests"];

  return (
    <BentoShell>
      <div className="flex h-full min-h-[160px] flex-col p-6">
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-kontxt-blue/70">Scope guard</p>
        <h3 className="mt-2 font-display text-lg font-semibold text-white">Boundaries built in</h3>
        <div className="mt-4 flex flex-wrap gap-2">
          {constraints.map((item) => (
            <span
              key={item}
              className="rounded-lg border border-white/[0.08] bg-white/[0.02] px-2.5 py-1.5 font-mono text-[10px] text-white/55"
            >
              {item}
            </span>
          ))}
        </div>
      </div>
    </BentoShell>
  );
}

function FlowTile() {
  return (
    <BentoShell className="min-h-[280px]">
      <div className="flex h-full flex-col p-6 lg:p-8">
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-kontxt-blue/70">Context flow</p>
        <h3 className="mt-2 font-display text-lg font-semibold text-white">Signals become one story</h3>

        <div className="relative mt-6 flex-1 space-y-0">
          <div className="absolute bottom-3 left-[7px] top-3 w-px bg-gradient-to-b from-kontxt-blue/40 via-kontxt-blue/20 to-transparent" />
          {bentoFlow.map((step, index) => (
            <div key={step.label} className="relative flex gap-4 pb-5 last:pb-0">
              <div className="relative z-10 mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border border-kontxt-blue/30 bg-void">
                <div className={cn("h-1.5 w-1.5 rounded-full", index === bentoFlow.length - 1 ? "bg-kontxt-blue" : "bg-kontxt-blue/50")} />
              </div>
              <div className="min-w-0 flex-1">
                <p className="font-mono text-[10px] uppercase tracking-wider text-white/60">{step.label}</p>
                <p className="mt-1 text-sm text-white/70">{step.value}</p>
              </div>
            </div>
          ))}
        </div>
      </div>
    </BentoShell>
  );
}

function PromptTile() {
  return (
    <BentoShell className="min-h-[280px]">
      <div className="flex h-full flex-col p-6 lg:p-8">
        <div className="flex items-center justify-between gap-4">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-kontxt-blue/70">One prompt</p>
            <h3 className="mt-2 font-display text-lg font-semibold text-white">Paste into any AI tool</h3>
          </div>
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-400/15 bg-emerald-400/[0.06] px-2 py-0.5 font-mono text-[9px] uppercase tracking-wider text-emerald-300/80">
            <Check size={10} />
            Scoped
          </span>
        </div>

        <div className="mt-5 flex-1 rounded-xl border border-white/[0.08] bg-black/30 p-4">
          <div className="mb-3 flex items-center gap-2">
            <Sparkles size={12} className="text-kontxt-blue/70" />
            <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-white/55">Generated prompt</span>
          </div>
          <p className="font-mono text-[12px] leading-[1.85] text-white/65">{bentoPromptPreview}</p>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          {bentoExportTargets.map((tool, index) => (
            <span
              key={tool}
              className={cn(
                "rounded-lg border px-2.5 py-1.5 font-mono text-[10px] transition-colors duration-300",
                index === 0
                  ? "border-kontxt-blue/30 bg-kontxt-blue/[0.08] text-kontxt-blue/90"
                  : "border-white/[0.08] bg-white/[0.02] text-white/50",
              )}
            >
              {tool}
            </span>
          ))}
          <span className="ml-auto inline-flex items-center gap-1 font-mono text-[10px] text-white/60">
            Export
            <ArrowRight size={12} />
          </span>
        </div>
      </div>
    </BentoShell>
  );
}

export function BentoSection() {
  return (
    <section id="platform" className="relative border-t border-white/[0.06] py-16 lg:py-20">
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_70%_45%_at_50%_0%,rgba(59,130,246,0.05),transparent)]" />
      </div>

      <Container className="relative">
        <SectionHeading
          eyebrow={bentoContent.eyebrow}
          title={bentoContent.title}
          description={bentoContent.description}
        />

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-80px" }}
          className="mt-14 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-12 lg:auto-rows-min lg:gap-4"
        >
          <motion.div variants={fadeUp} className="sm:col-span-2 lg:col-span-7 lg:row-span-2">
            <MemoryTile />
          </motion.div>

          <motion.div
            variants={fadeUp}
            className="grid gap-4 sm:col-span-2 lg:col-span-5 lg:col-start-8 lg:row-span-2 lg:grid-rows-[auto_1fr]"
          >
            <div className="grid grid-cols-2 gap-4">
              {bentoStats.map((stat) => (
                <StatTile key={stat.label} value={stat.value} label={stat.label} />
              ))}
            </div>
            <ScopeTile />
          </motion.div>

          <motion.div variants={fadeUp} className="sm:col-span-2 lg:col-span-5 lg:row-start-3">
            <FlowTile />
          </motion.div>

          <motion.div variants={fadeUp} className="sm:col-span-2 lg:col-span-7 lg:col-start-6 lg:row-start-3">
            <PromptTile />
          </motion.div>
        </motion.div>
      </Container>
    </section>
  );
}
