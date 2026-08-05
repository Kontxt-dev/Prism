"use client";

import { LogoMark } from "@/components/ui/logo";
import { cn } from "@/lib/utils";

export const AUTH_AURORA_STOPS: [string, string, string] = ["#A8B8D8", "#2B4484", "#1B2A4B"];

type AuthBrandPanelProps = {
  className?: string;
};

/** Transparent cutout — page aurora shows through; surface frame is drawn by parent shadow */
export function AuthBrandPanel({ className }: AuthBrandPanelProps) {
  return (
    <aside className={cn("relative flex h-full min-h-[536px] w-full flex-col justify-between bg-transparent p-9 xl:p-11", className)}>
      <div className="flex items-center gap-3">
        <LogoMark size="sm" />
        <span className="text-[17px] font-semibold tracking-[-0.03em] text-white">
          Kontxt<span className="text-[#8BA3D4]">.dev</span>
        </span>
      </div>

      <div className="max-w-[340px] pb-2">
        <h2 className="font-display text-[2.35rem] font-semibold leading-[1.15] tracking-[-0.03em] text-white xl:text-[2.65rem]">
          Nothing starts
          <br />
          from zero
        </h2>
        <p className="mt-4 text-[14px] leading-relaxed text-white/75">
          Bring your entire engineering stack together into a single source of truth, without the
          hassle of managing multiple tools.
        </p>
      </div>
    </aside>
  );
}

type AuthFormMotionProps = {
  children: React.ReactNode;
  from?: "left" | "right";
  className?: string;
};

/** Pass-through wrapper — route enter/exit is handled by the auth layout AnimatePresence */
export function AuthFormMotion({ children, className }: AuthFormMotionProps) {
  return <div className={className}>{children}</div>;
}
