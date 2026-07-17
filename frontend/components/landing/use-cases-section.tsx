"use client";

import { AnimatePresence, motion } from "framer-motion";
import { useState } from "react";
import { useCases } from "@/config/site";
import { Container } from "@/components/ui/container";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp } from "@/lib/motion";
import { cn } from "@/lib/utils";

function splitSteps(steps: readonly string[]) {
  const items = steps.filter((step) => !step.toLowerCase().startsWith("total:"));
  const total = steps.find((step) => step.toLowerCase().startsWith("total:"))?.replace(/^total:\s*/i, "");
  return { items, total };
}

function parseSavings(savings: string) {
  return savings.split(",").map((part) => {
    const trimmed = part.trim();
    const match = trimmed.match(/^([\d.]+%?(?:\s+[a-z]+)?)\s+(.+)$/i);
    if (!match) return { value: trimmed, label: "" };
    return { value: match[1], label: match[2] };
  });
}

export function UseCasesSection() {
  const [activeCase, setActiveCase] = useState(0);
  const currentCase = useCases[activeCase];
  const without = splitSteps(currentCase.withoutKontxt);
  const withKontxt = splitSteps(currentCase.withKontxt);
  const savingsParts = parseSavings(currentCase.savings);

  return (
    <section className="relative border-t border-white/[0.06] py-20 lg:py-28">
      <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/12 to-transparent" />
      <div className="pointer-events-none absolute left-1/2 top-20 h-72 w-[40rem] -translate-x-1/2 bg-[radial-gradient(ellipse_at_center,rgba(59,130,246,0.06),transparent_72%)]" />

      <Container className="relative">
        <SectionHeading
          eyebrow="Real-world scenarios"
          title="Before & after Kontxt"
          description="Hours of digging become one scoped prompt."
        />

        <motion.div
          variants={fadeUp}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-80px" }}
          className="mx-auto mt-14 max-w-4xl"
        >
          <div
            role="tablist"
            aria-label="Scenario categories"
            className="flex items-center justify-center gap-8 sm:gap-10"
          >
            {useCases.map((useCase, index) => (
              <button
                key={useCase.category}
                role="tab"
                aria-selected={activeCase === index}
                onClick={() => setActiveCase(index)}
                className={cn(
                  "relative pb-3 font-display text-sm tracking-tight transition-colors duration-300",
                  activeCase === index ? "text-white" : "text-white/35 hover:text-white/60",
                )}
              >
                {useCase.category}
                {activeCase === index && (
                  <motion.span
                    layoutId="use-case-underline"
                    className="absolute inset-x-1 bottom-0 h-px bg-gradient-to-r from-transparent via-kontxt-blue to-transparent"
                    transition={{ type: "spring", stiffness: 420, damping: 36 }}
                  />
                )}
              </button>
            ))}
          </div>

          <AnimatePresence mode="wait">
            <motion.div
              key={activeCase}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.38, ease: [0.22, 1, 0.36, 1] }}
              className="mt-10 overflow-hidden rounded-3xl border border-white/[0.07] bg-gradient-to-b from-white/[0.035] to-transparent"
            >
              <div className="h-px bg-gradient-to-r from-transparent via-white/14 to-transparent" />

              <div className="px-6 py-10 sm:px-10 sm:py-12">
                <p className="text-center font-mono text-[10px] uppercase tracking-[0.22em] text-white/30">
                  Scenario
                </p>
                <p className="mx-auto mt-3 max-w-2xl text-center font-display text-xl font-medium tracking-tight text-white sm:text-2xl">
                  {currentCase.scenario}
                </p>

                <div className="mt-12 grid gap-10 border-t border-white/[0.06] pt-12 lg:grid-cols-2 lg:gap-8">
                  <div className="lg:pr-4">
                    <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-white/30">
                      Without
                    </p>
                    <ul className="mt-6 space-y-4">
                      {without.items.map((step, index) => (
                        <motion.li
                          key={step}
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{ delay: 0.04 * index, duration: 0.35 }}
                          className="text-[15px] leading-relaxed text-white/38"
                        >
                          {step}
                        </motion.li>
                      ))}
                    </ul>
                    {without.total && (
                      <p className="mt-8 border-t border-white/[0.06] pt-5 font-display text-[14px] text-white/45">
                        {without.total}
                      </p>
                    )}
                  </div>

                  <div className="rounded-2xl border border-kontxt-blue/15 bg-gradient-to-br from-kontxt-blue/[0.08] via-kontxt-blue/[0.03] to-transparent p-6 sm:p-7">
                    <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-kontxt-lightBlue/65">
                      With Kontxt
                    </p>
                    <ul className="mt-6 space-y-4">
                      {withKontxt.items.map((step, index) => (
                        <motion.li
                          key={step}
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{ delay: 0.05 * index, duration: 0.35 }}
                          className="text-[15px] leading-relaxed text-white/78"
                        >
                          {step}
                        </motion.li>
                      ))}
                    </ul>
                    {withKontxt.total && (
                      <p className="mt-8 border-t border-white/[0.08] pt-5 font-display text-[14px] font-medium text-white">
                        {withKontxt.total}
                      </p>
                    )}
                  </div>
                </div>
              </div>

              <div className="border-t border-white/[0.06] bg-white/[0.015] px-6 py-9 sm:px-10">
                <div className="flex flex-wrap items-end justify-center gap-12 sm:gap-16">
                  {savingsParts.map((part) => (
                    <div key={`${part.value}-${part.label}`} className="text-center">
                      <p className="font-display text-3xl font-semibold tracking-tight text-gradient sm:text-4xl">
                        {part.value}
                      </p>
                      <p className="mt-2 font-mono text-[10px] uppercase tracking-[0.18em] text-white/35">
                        {part.label}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            </motion.div>
          </AnimatePresence>
        </motion.div>
      </Container>
    </section>
  );
}
