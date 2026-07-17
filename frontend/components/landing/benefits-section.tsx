"use client";

import { motion } from "framer-motion";
import { benefits } from "@/config/site";
import { Container } from "@/components/ui/container";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp, staggerContainer } from "@/lib/motion";

export function BenefitsSection() {
  return (
    <section className="relative py-16 lg:py-20">
      <div className="section-glow" />
      <Container className="relative">
        <SectionHeading
          eyebrow="Return on Investment"
          title="Massive savings, immediate impact"
          description="Stop bleeding money on wasted tokens and developer time. Kontxt pays for itself in the first month."
        />

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-60px" }}
          className="mt-12 grid gap-6 sm:grid-cols-2 lg:grid-cols-4"
        >
          {benefits.map((benefit) => (
            <motion.div
              key={benefit.label}
              variants={fadeUp}
              className="glass-card group px-7 py-8 text-center sm:px-8 sm:py-10"
            >
              <div className="mb-4 font-display text-4xl font-bold text-gradient">{benefit.stat}</div>
              <h3 className="font-display text-sm font-semibold uppercase tracking-wider text-white/90">
                {benefit.label}
              </h3>
              <p className="mt-3 text-sm leading-relaxed text-white/45">{benefit.description}</p>
            </motion.div>
          ))}
        </motion.div>

        <motion.div
          variants={fadeUp}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true }}
          className="mt-12 text-center"
        >
          <p className="mx-auto max-w-2xl text-sm leading-relaxed text-white/40">
            Average engineering team of 10 saves <span className="text-white/70">$50K-150K annually</span> in
            token costs and developer productivity. ROI realized in the first 30 days.
          </p>
        </motion.div>
      </Container>
    </section>
  );
}
