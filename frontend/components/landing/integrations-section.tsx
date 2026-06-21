"use client";

import { motion } from "framer-motion";
import { ArrowRight } from "lucide-react";
import { useState } from "react";
import { integrationGroups, integrationsContent, siteConfig } from "@/config/site";
import { Container } from "@/components/ui/container";
import { LogoMark } from "@/components/ui/logo";
import { SectionHeading } from "@/components/ui/section-heading";
import { fadeUp, staggerContainer } from "@/lib/motion";
import { cn } from "@/lib/utils";

function IntegrationPanel({
  group,
  variant,
  onHover,
}: {
  group: (typeof integrationGroups)[number];
  variant: "export" | "ingest";
  onHover: () => void;
}) {
  return (
    <article
      className={cn("integrations-panel", variant === "export" ? "integrations-panel-export" : "integrations-panel-ingest")}
      onMouseEnter={onHover}
    >
      <div className="integrations-panel-head">
        <span className="integrations-panel-label">{group.label}</span>
        <h3 className="integrations-panel-title">{group.title}</h3>
        <p className="integrations-panel-lead">{group.lead}</p>
      </div>

      <ul className="integrations-panel-list">
        {group.items.map((item) => (
          <li key={item.name} className="integrations-panel-row">
            <div className="integrations-panel-row-main">
              <span className="integrations-panel-row-name">{item.name}</span>
              <span className="integrations-panel-row-detail">{item.detail}</span>
            </div>
            <span
              className={cn(
                "integrations-panel-status",
                item.status === "ready" ? "integrations-panel-status-ready" : "integrations-panel-status-soon",
              )}
            >
              {item.status === "ready" ? "Live" : "Soon"}
            </span>
          </li>
        ))}
      </ul>
    </article>
  );
}

export function IntegrationsSection() {
  const [focus, setFocus] = useState<"export" | "center" | "ingest">("center");

  return (
    <section id="integrations" className="relative overflow-hidden border-t border-white/[0.06] py-24 lg:py-32">
      <div className="pointer-events-none absolute inset-0" aria-hidden>
        <div className="absolute inset-x-0 top-1/2 h-[560px] -translate-y-1/2 bg-[radial-gradient(ellipse_70%_45%_at_50%_50%,rgba(34,211,238,0.04),transparent_68%)]" />
      </div>

      <Container className="relative">
        <SectionHeading
          eyebrow={integrationsContent.eyebrow}
          title={integrationsContent.title}
          description={integrationsContent.description}
        />

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-80px" }}
          className="mt-16 lg:mt-20"
        >
          <div className="integrations-hub">
            <motion.div variants={fadeUp} className="integrations-hub-col order-2 lg:order-1">
              <IntegrationPanel
                group={integrationGroups[0]}
                variant="export"
                onHover={() => setFocus("export")}
              />
            </motion.div>

            <motion.div
              variants={fadeUp}
              className={cn("integrations-hub-center order-1 lg:order-2", focus === "center" && "integrations-hub-center-active")}
              onMouseEnter={() => setFocus("center")}
            >
              <div className="integrations-hub-line integrations-hub-line-left hidden lg:block" />
              <div className="integrations-hub-line integrations-hub-line-right hidden lg:block" />

              <div className="integrations-hub-core">
                <LogoMark size="lg" />
                <p className="integrations-hub-tagline">{siteConfig.tagline}</p>
                <p className="integrations-hub-motto">{integrationsContent.centerMotto}</p>

                <div className="integrations-hub-flow">
                  <span className="integrations-hub-flow-item">
                    <ArrowRight size={12} className="rotate-180 text-white/25" />
                    Context in
                  </span>
                  <span className="integrations-hub-flow-divider" />
                  <span className="integrations-hub-flow-item">
                    Prompts out
                    <ArrowRight size={12} className="text-white/25" />
                  </span>
                </div>
              </div>
            </motion.div>

            <motion.div variants={fadeUp} className="integrations-hub-col order-3">
              <IntegrationPanel
                group={integrationGroups[1]}
                variant="ingest"
                onHover={() => setFocus("ingest")}
              />
            </motion.div>
          </div>

          <motion.p variants={fadeUp} className="integrations-footnote">
            {siteConfig.description}
          </motion.p>
        </motion.div>
      </Container>
    </section>
  );
}
