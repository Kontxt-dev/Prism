"use client";

import { AnimatePresence, motion, useMotionTemplate, useMotionValue, useSpring } from "framer-motion";
import {
  ArrowRight,
  Check,
  Copy,
  FileCode2,
  GitPullRequest,
  MessageSquare,
  Sparkles,
  Zap,
} from "lucide-react";
import Image from "next/image";
import { useCallback, useEffect, useState } from "react";
import { siteConfig } from "@/config/site";
import { cn } from "@/lib/utils";

const sources = [
  { icon: FileCode2, label: "Codebase" },
  { icon: Zap, label: "Logs" },
  { icon: GitPullRequest, label: "PRs" },
  { icon: MessageSquare, label: "Input" },
];

const tools = ["Cursor", "Claude", "GPT", "Copilot"] as const;

const stepMeta = [
  {
    title: "Parse intent",
    detail: "Goal extracted from your task",
    highlight: "intent" as const,
  },
  {
    title: "Scope guard",
    detail: "Change budget enforced",
    highlight: "scope" as const,
  },
  {
    title: "Optimize",
    detail: "Constraints & patterns applied",
    highlight: "optimize" as const,
  },
];

const promptParts = {
  lead: "Add refresh token support to existing JWT auth.",
  inspect: "Inspect auth/router.py first.",
  scope: "Max 3 files, no architecture changes,",
  tail: "follow existing patterns.",
};

export function HeroVisual() {
  const [activeStep, setActiveStep] = useState(0);
  const [selectedTool, setSelectedTool] = useState<(typeof tools)[number]>("Cursor");
  const [paused, setPaused] = useState(false);
  const [copied, setCopied] = useState(false);

  const rotateX = useSpring(useMotionValue(0), { stiffness: 180, damping: 22 });
  const rotateY = useSpring(useMotionValue(0), { stiffness: 180, damping: 22 });
  const transform = useMotionTemplate`perspective(1200px) rotateX(${rotateX}deg) rotateY(${rotateY}deg)`;

  useEffect(() => {
    if (paused) return;
    const timer = setInterval(() => {
      setActiveStep((step) => (step + 1) % stepMeta.length);
    }, 3800);
    return () => clearInterval(timer);
  }, [paused]);

  const handleMouseMove = useCallback(
    (e: React.MouseEvent<HTMLDivElement>) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width - 0.5;
      const y = (e.clientY - rect.top) / rect.height - 0.5;
      rotateY.set(x * 5);
      rotateX.set(y * -4);
    },
    [rotateX, rotateY],
  );

  const handleMouseLeave = useCallback(() => {
    rotateX.set(0);
    rotateY.set(0);
    setPaused(false);
  }, [rotateX, rotateY]);

  const handleExport = () => {
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const highlight = stepMeta[activeStep]?.highlight ?? "intent";

  return (
    <motion.div
      initial={{ opacity: 0, y: 32 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.9, delay: 0.15, ease: [0.16, 1, 0.3, 1] }}
      className="hero-visual relative w-full max-w-[460px]"
      onMouseMove={handleMouseMove}
      onMouseLeave={handleMouseLeave}
      onMouseEnter={() => setPaused(true)}
    >
      <div className="hero-visual-layer hero-visual-layer-back" />
      <div className="hero-visual-layer hero-visual-layer-mid" />

      <motion.div style={{ transform }} className="hero-visual-main">
        <div className="hero-visual-chrome">
          <div className="flex items-center gap-3">
            <div className="flex gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-white/18" />
              <span className="h-2.5 w-2.5 rounded-full bg-white/10" />
              <span className="h-2.5 w-2.5 rounded-full bg-white/10" />
            </div>
            <span className="hero-live-pill">
              <span className="hero-live-dot" />
              Live
            </span>
          </div>
          <span className="font-mono text-[10px] tracking-[0.14em] text-white/30">kontxt · prompt studio</span>
        </div>

        <div className="hero-visual-body">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-kontxt-blue/75">
                Scoped output
              </p>
              <p className="mt-2 font-display text-xl font-semibold tracking-tight text-white/95">
                Ready for your AI tool
              </p>
            </div>
            <div className="hero-logo-tile">
              <Image
                src="/logo.png"
                alt={siteConfig.name}
                width={52}
                height={52}
                className="h-full w-full object-cover"
              />
            </div>
          </div>

          <div className="hero-status-strip mt-5">
            <div className="hero-status-chip">
              <span className="text-white/35">Sources</span>
              <span className="text-white/80">4 linked</span>
            </div>
            <div className="hero-status-divider" />
            <div className="hero-status-chip">
              <span className="text-white/35">Budget</span>
              <span className="text-white/80">≤ 3 files</span>
            </div>
            <div className="hero-status-divider" />
            <div className="hero-status-chip">
              <span className="text-white/35">Policy</span>
              <span className="text-white/80">No rewrites</span>
            </div>
          </div>

          <div className="mt-5">
            <div className="mb-3 flex items-center justify-between">
              <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-white/30">Pipeline</p>
              <AnimatePresence mode="wait">
                <motion.p
                  key={activeStep}
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.25 }}
                  className="font-mono text-[10px] text-white/40"
                >
                  {stepMeta[activeStep]?.detail}
                </motion.p>
              </AnimatePresence>
            </div>

            <div className="hero-pipeline">
              <div className="hero-pipeline-track">
                <motion.div
                  className="hero-pipeline-fill"
                  animate={{ width: `${((activeStep + 1) / stepMeta.length) * 100}%` }}
                  transition={{ duration: 0.55, ease: [0.16, 1, 0.3, 1] }}
                />
              </div>

              <div className="mt-3 grid grid-cols-3 gap-2">
                {stepMeta.map((step, i) => {
                  const active = i === activeStep;
                  const done = i < activeStep;
                  return (
                    <button
                      key={step.title}
                      type="button"
                      onClick={() => setActiveStep(i)}
                      className={cn("hero-pipeline-step", active && "hero-pipeline-step-active", done && "hero-pipeline-step-done")}
                    >
                      <span className="font-mono text-[9px]">{String(i + 1).padStart(2, "0")}</span>
                      <span className="mt-1 block font-display text-[11px] font-medium">{step.title}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          <div className="hero-prompt mt-5">
            <div className="mb-3 flex items-center gap-2">
              <Sparkles size={12} className="text-kontxt-blue/70" />
              <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-white/30">Generated prompt</span>
              <span className="h-px flex-1 bg-white/[0.06]" />
              <span className="hero-scoped-badge">
                <Check size={10} />
                Scoped
              </span>
            </div>

            <AnimatePresence mode="wait">
              <motion.p
                key={activeStep}
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
                className="font-mono text-[12px] leading-[1.85] sm:text-[13px]"
              >
                <span className={cn("transition-colors duration-300", highlight === "intent" ? "text-white/90" : "text-white/45")}>
                  {promptParts.lead}{" "}
                </span>
                <span className={cn("transition-colors duration-300", highlight === "intent" ? "text-kontxt-blue/90" : "text-white/45")}>
                  {promptParts.inspect}{" "}
                </span>
                <span className={cn("transition-colors duration-300", highlight === "scope" ? "text-kontxt-lightBlue/90" : "text-white/45")}>
                  {promptParts.scope}{" "}
                </span>
                <span className={cn("transition-colors duration-300", highlight === "optimize" ? "text-emerald-300/90" : "text-white/45")}>
                  {promptParts.tail}
                </span>
              </motion.p>
            </AnimatePresence>
          </div>

          <div className="mt-4 flex flex-wrap gap-1.5">
            {sources.map(({ icon: Icon, label }) => (
              <span key={label} className="hero-source-chip group">
                <Icon size={11} className="text-kontxt-blue/70 transition-colors group-hover:text-kontxt-blue" />
                {label}
              </span>
            ))}
          </div>

          <div className="mt-6 border-t border-white/[0.06] pt-5">
            <p className="mb-3 font-mono text-[10px] uppercase tracking-[0.16em] text-white/28">Export target</p>
            <div className="flex flex-wrap items-center gap-2">
              {tools.map((tool) => (
                <button
                  key={tool}
                  type="button"
                  onClick={() => setSelectedTool(tool)}
                  className={cn("hero-tool-chip", selectedTool === tool && "hero-tool-chip-active")}
                >
                  {tool}
                </button>
              ))}

              <button type="button" onClick={handleExport} className="hero-export-btn ml-auto">
                <AnimatePresence mode="wait" initial={false}>
                  {copied ? (
                    <motion.span
                      key="copied"
                      initial={{ opacity: 0, y: 4 }}
                      animate={{ opacity: 1, y: 0 }}
                      exit={{ opacity: 0, y: -4 }}
                      className="inline-flex items-center gap-1.5"
                    >
                      <Check size={13} />
                      Copied
                    </motion.span>
                  ) : (
                    <motion.span
                      key="export"
                      initial={{ opacity: 0, y: 4 }}
                      animate={{ opacity: 1, y: 0 }}
                      exit={{ opacity: 0, y: -4 }}
                      className="inline-flex items-center gap-1.5"
                    >
                      <Copy size={13} />
                      Export
                      <ArrowRight size={13} />
                    </motion.span>
                  )}
                </AnimatePresence>
              </button>
            </div>
            <p className="mt-3 font-mono text-[10px] text-white/25">
              Sending to <span className="text-white/50">{selectedTool}</span> · formatted for your assistant
            </p>
          </div>
        </div>
      </motion.div>
    </motion.div>
  );
}
