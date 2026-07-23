"use client";

import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import { fadeUp } from "@/lib/motion";

interface SectionHeadingProps {
  eyebrow?: string;
  title: string;
  description?: string;
  className?: string;
}

export function SectionHeading({ eyebrow, title, description, className }: SectionHeadingProps) {
  return (
    <motion.div
      variants={fadeUp}
      initial="hidden"
      whileInView="visible"
      viewport={{ once: true, margin: "-60px" }}
      className={cn("mx-auto max-w-2xl text-center", className)}
    >
      {eyebrow && (
        <span className="mb-4 inline-flex rounded-full border border-brand/20 bg-brand-soft px-3 py-1.5 text-[13px] font-medium text-brand">{eyebrow}</span>
      )}
      <h2 className="heading-display text-3xl sm:text-4xl lg:text-[2.75rem] lg:leading-[1.12]">
        {title}
      </h2>
      {description && <p className="body-lg mt-4">{description}</p>}
    </motion.div>
  );
}
