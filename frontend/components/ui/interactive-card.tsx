"use client";

import { motion, useReducedMotion } from "framer-motion";
import { cn } from "@/lib/utils";
import { cardSpring } from "@/lib/motion";

export function InteractiveCard({
  children,
  className,
  onClick,
}: {
  children: React.ReactNode;
  className?: string;
  onClick?: () => void;
}) {
  const reduce = useReducedMotion();

  if (reduce) {
    return (
      <div
        className={cn(
          "relative overflow-hidden rounded-[10px] border border-line bg-surface shadow-card light-edge",
          className,
        )}
        onClick={onClick}
      >
        {children}
      </div>
    );
  }

  return (
    <motion.div
      className={cn(
        "relative overflow-hidden rounded-[10px] border border-line bg-surface shadow-card light-edge",
        "will-change-transform",
        className,
      )}
      initial="rest"
      whileHover="hover"
      whileTap="tap"
      variants={cardSpring}
      onClick={onClick}
    >
      {children}
    </motion.div>
  );
}
