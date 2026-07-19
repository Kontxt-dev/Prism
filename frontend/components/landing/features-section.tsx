"use client";

import { motion } from "framer-motion";
import { features } from "@/config/site";
import { Container } from "@/components/ui/container";
import { GlassCard } from "@/components/ui/glass-card";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp, staggerContainer } from "@/lib/motion";

export function FeaturesSection() {
  return (
    <section id="features" className="relative py-16 lg:py-20">
      <div className="section-glow" />
      <Container className="relative">
        <SectionHeading
          eyebrow="Capabilities"
          title="The brain behind every AI assistant"
          description="Stop digging. Stop wasting tokens. Kontxt remembers everything across your dev stack and delivers one perfect prompt."
        />

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-60px" }}
          className="mt-16 grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
        >
          {features.map((feature) => (
            <motion.div key={feature.title} variants={fadeUp}>
              <GlassCard accent={feature.accent} className="h-full">
                <h3 className="font-display text-lg font-semibold text-white">{feature.title}</h3>
                <p className="mt-2.5 text-sm leading-relaxed text-white/60">{feature.description}</p>
              </GlassCard>
            </motion.div>
          ))}
        </motion.div>
      </Container>
    </section>
  );
}
