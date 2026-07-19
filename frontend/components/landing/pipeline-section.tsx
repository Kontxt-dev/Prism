"use client";

import { motion } from "framer-motion";
import { useState } from "react";
import { pipelineSteps } from "@/config/site";
import { Container } from "@/components/ui/container";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp, staggerContainer } from "@/lib/motion";
import { cn } from "@/lib/utils";

export function PipelineSection() {
  const [activeStep, setActiveStep] = useState(0);

  return (
    <section id="pipeline" className="border-t border-white/[0.06] py-16 lg:py-20">
      <Container>
        <SectionHeading
          eyebrow="How it works"
          title="One prompt instead of dozens"
          description="Kontxt monitors your entire dev stack, understands what needs to be done, gathers all relevant context, and delivers one perfect prompt. No digging. No token waste."
        />

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-80px" }}
          className="mt-16 lg:mt-20"
        >
          <div className="pipeline-grid overflow-hidden rounded-2xl border border-white/[0.08]">
            {pipelineSteps.map((step, index) => {
              const active = activeStep === index;

              return (
                <motion.button
                  key={step.step}
                  type="button"
                  variants={fadeUp}
                  onMouseEnter={() => setActiveStep(index)}
                  onFocus={() => setActiveStep(index)}
                  onClick={() => setActiveStep(index)}
                  className={cn("pipeline-step", active && "pipeline-step-active")}
                >
                  <span className="pipeline-step-index">{step.step}</span>
                  <h3 className="pipeline-step-title">{step.title}</h3>
                  <p className="pipeline-step-detail">{step.detail}</p>
                </motion.button>
              );
            })}
          </div>

          <motion.p variants={fadeUp} className="mt-8 text-center font-mono text-[11px] text-white/55">
            {String(activeStep + 1).padStart(2, "0")} / {String(pipelineSteps.length).padStart(2, "0")} Â·{" "}
            {pipelineSteps[activeStep]?.title}
          </motion.p>
        </motion.div>
      </Container>
    </section>
  );
}
