"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { ArrowRight } from "lucide-react";
import { ctaContent } from "@/config/site";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { fadeUp } from "@/lib/motion";

export function CTASection() {
  return (
    <section className="relative py-16 lg:py-20">
      <Container>
        <motion.div
          variants={fadeUp}
          initial="hidden"
          whileInView="visible"
          viewport={{ once: true, margin: "-60px" }}
          className="glass-strong relative overflow-hidden rounded-3xl px-8 py-16 text-center sm:px-16 lg:py-20"
        >
          <div className="pointer-events-none absolute -left-20 top-0 h-56 w-56 rounded-full bg-kontxt-blue/10 blur-[90px]" />
          <div className="pointer-events-none absolute -right-20 bottom-0 h-56 w-56 rounded-full bg-kontxt-lightBlue/10 blur-[90px]" />
          <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/10 to-transparent" />

          <div className="relative">
            <span className="eyebrow">{ctaContent.eyebrow}</span>
            <h2 className="heading-display mx-auto mt-4 max-w-2xl text-3xl sm:text-4xl lg:text-5xl">
              {ctaContent.title}
            </h2>
            <p className="body-lg mx-auto mt-4 max-w-xl">{ctaContent.description}</p>
            <div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link href="/signup">
                <Button className="group min-w-[180px] bg-white text-void hover:bg-white/90">
                  {ctaContent.primary}
                  <ArrowRight size={16} className="transition-transform group-hover:translate-x-0.5" />
                </Button>
              </Link>
              <Link href="/login">
                <Button className="glass min-w-[180px] text-white/80 hover:text-white">
                  {ctaContent.secondary}
                </Button>
              </Link>
            </div>
          </div>
        </motion.div>
      </Container>
    </section>
  );
}
