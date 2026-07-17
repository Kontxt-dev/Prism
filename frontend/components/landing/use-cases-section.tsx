"use client";

import { motion } from "framer-motion";
import { ArrowRight, Check, X } from "lucide-react";
import { useState } from "react";
import { useCases } from "@/config/site";
import { Container } from "@/components/ui/container";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp } from "@/lib/motion";
import { cn } from "@/lib/utils";

export function UseCasesSection() {
  const [activeCase, setActiveCase] = useState(0);
  const currentCase = useCases[activeCase];

  return (
    <section className="relative py-16 lg:py-20">
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_70%_45%_at_50%_-10%,rgba(59,130,246,0.04),transparent)]" />
      </div>
      <Container className="relative">
        <SectionHeading
          eyebrow="Real-world scenarios"
          title="Before & after Kontxt"
          description="See how Kontxt eliminates hours of context gathering and dozens of AI prompts for common development tasks."
        />

        <div className="mt-12">
          <div className="inline-flex flex-wrap gap-2 rounded-2xl border border-white/[0.08] bg-white/[0.02] p-2 backdrop-blur-xl">
            {useCases.map((useCase, index) => (
              <button
                key={useCase.category}
                onClick={() => setActiveCase(index)}
                className={cn(
                  "rounded-xl border px-5 py-2.5 font-display text-sm font-medium transition-all duration-300",
                  activeCase === index
                    ? "border-kontxt-blue/30 bg-kontxt-blue/10 text-white shadow-[0_0_20px_rgba(59,130,246,0.12)]"
                    : "border-transparent bg-transparent text-white/60 hover:border-white/[0.12] hover:bg-white/[0.03] hover:text-white/90",
                )}
              >
                {useCase.category}
              </button>
            ))}
          </div>

          <motion.div
            key={activeCase}
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4 }}
            className="mt-8"
          >
            <div className="relative mb-6 overflow-hidden rounded-2xl border border-white/[0.08] bg-gradient-to-br from-white/[0.04] to-transparent p-6 backdrop-blur-xl">
              <div className="pointer-events-none absolute inset-0 opacity-60" />
              <div className="flex items-start gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-kontxt-blue/20 bg-kontxt-blue/10">
                  <ArrowRight className="h-4 w-4 text-kontxt-blue" />
                </div>
                <div>
                  <p className="font-mono text-[11px] uppercase tracking-wider text-white/40">Scenario</p>
                  <p className="mt-1 font-display text-lg font-medium text-white">{currentCase.scenario}</p>
                </div>
              </div>
            </div>

            <div className="grid gap-6 lg:grid-cols-2">
              <motion.div
                variants={fadeUp}
                className="relative overflow-hidden rounded-2xl border border-white/[0.08] bg-gradient-to-br from-white/[0.03] to-transparent p-0 backdrop-blur-xl"
              >
                <div className="border-b border-white/[0.06] bg-white/[0.02] px-6 py-4">
                  <div className="flex items-center gap-2">
                    <X className="h-4 w-4 text-red-400" />
                    <h3 className="font-display text-sm font-semibold text-white">Without Kontxt</h3>
                  </div>
                </div>
                <div className="p-6">
                  <ul className="space-y-3">
                    {currentCase.withoutKontxt.map((step, index) => (
                      <li key={index} className="flex items-start gap-3 text-sm text-white/50">
                        <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-white/20" />
                        {step}
                      </li>
                    ))}
                  </ul>
                </div>
              </motion.div>

              <motion.div
                variants={fadeUp}
                className="relative overflow-hidden rounded-2xl border border-kontxt-blue/20 bg-gradient-to-br from-kontxt-blue/[0.06] to-transparent p-0 backdrop-blur-xl"
              >
                <div className="border-b border-kontxt-blue/20 bg-kontxt-blue/[0.06] px-6 py-4">
                  <div className="flex items-center gap-2">
                    <Check className="h-4 w-4 text-emerald-400" />
                    <h3 className="font-display text-sm font-semibold text-white">With Kontxt</h3>
                  </div>
                </div>
                <div className="p-6">
                  <ul className="space-y-3">
                    {currentCase.withKontxt.map((step, index) => (
                      <li key={index} className="flex items-start gap-3 text-sm text-white/70">
                        <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400/70" />
                        {step}
                      </li>
                    ))}
                  </ul>
                </div>
              </motion.div>
            </div>

            <motion.div
              variants={fadeUp}
              className="mt-6 overflow-hidden rounded-2xl border border-emerald-400/20 bg-gradient-to-r from-emerald-400/[0.08] via-emerald-400/[0.04] to-transparent p-6 text-center backdrop-blur-xl"
            >
              <p className="font-display text-xl font-semibold text-emerald-300">{currentCase.savings}</p>
            </motion.div>
          </motion.div>
        </div>
      </Container>
    </section>
  );
}
