"use client";

import { motion } from "framer-motion";
import { AlertCircle, Clock, Layers, Zap } from "lucide-react";
import { problemPoints } from "@/config/site";
import { Container } from "@/components/ui/container";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp, staggerContainer } from "@/lib/motion";

const icons = {
  "Too many tools, scattered context": Layers,
  "Token waste on research prompts": Zap,
  "AI lacks full picture": AlertCircle,
  "Context switching kills flow": Clock,
};

export function ProblemSection() {
  return (
    <section className="relative border-t border-white/[0.06] py-16 lg:py-20">
      {/* Subtle background */}
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_80%_50%_at_50%_-20%,rgba(59,130,246,0.03),transparent)]" />
      </div>

      <Container className="relative">
        <SectionHeading
          eyebrow="The Problem"
          title="Why developers waste hours every day"
          description="Before Kontxt, getting context for AI assistants meant juggling multiple tools, wasting tokens on research, and losing focus."
        />

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-100px" }}
          className="mx-auto mt-12 grid max-w-6xl gap-6 sm:grid-cols-2"
        >
          {problemPoints.map((problem) => {
            const Icon = icons[problem.title as keyof typeof icons];
            
            return (
              <motion.div
                key={problem.title}
                variants={fadeUp}
                className="group relative"
              >
                <div className="relative h-full overflow-hidden rounded-2xl border border-white/[0.08] bg-gradient-to-br from-white/[0.05] to-transparent p-8 backdrop-blur-xl transition-all duration-300 hover:border-white/[0.12]">
                  {/* Subtle hover gradient */}
                  <div className="absolute inset-0 bg-gradient-to-br from-kontxt-blue/[0.03] to-transparent opacity-0 transition-opacity duration-300 group-hover:opacity-100" />
                  
                  <div className="relative">
                    {/* Minimal icon */}
                    <div className="mb-6 inline-flex h-12 w-12 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.03] transition-colors duration-300 group-hover:border-kontxt-blue/20 group-hover:bg-kontxt-blue/[0.05]">
                      <Icon className="h-5 w-5 text-white/60 transition-colors duration-300 group-hover:text-kontxt-blue" />
                    </div>

                    {/* Content */}
                    <h3 className="mb-3 font-display text-xl font-semibold text-white">
                      {problem.title}
                    </h3>
                    <p className="mb-6 text-[15px] leading-relaxed text-white/50">
                      {problem.description}
                    </p>

                    {/* Clean impact label */}
                    <div className="inline-flex max-w-full items-center gap-2.5 rounded-xl border border-white/[0.08] bg-white/[0.02] px-3.5 py-2.5 backdrop-blur-xl">
                      <div className="h-1.5 w-1.5 shrink-0 rounded-full bg-kontxt-blue/70" />
                      <span className="font-mono text-[11px] font-medium uppercase tracking-wider text-white/60">
                        {problem.impact}
                      </span>
                    </div>
                  </div>
                </div>
              </motion.div>
            );
          })}
        </motion.div>

        {/* Simple bottom text */}
        <motion.div
          initial={{ opacity: 0 }}
          whileInView={{ opacity: 1 }}
          viewport={{ once: true }}
          transition={{ delay: 0.3 }}
          className="mt-12 text-center"
        >
          <p className="text-sm text-white/40">
            These problems compound daily. <span className="text-kontxt-blue">Kontxt solves all of them.</span>
          </p>
        </motion.div>
      </Container>
    </section>
  );
}
