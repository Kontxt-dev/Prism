import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type IconProps = {
  className?: string;
  strokeWidth?: number;
};

/** Shared geometry for sidebar marks — optical weight matched across set */
function SidebarSvg({
  className,
  strokeWidth = 1.5,
  children,
}: IconProps & { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={cn("h-[17px] w-[17px]", className)}
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      {children}
    </svg>
  );
}

export function IconDashboard({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <rect x="3.5" y="3.5" width="7" height="7" rx="1.75" />
      <rect x="13.5" y="3.5" width="7" height="4.5" rx="1.5" />
      <rect x="13.5" y="10.5" width="7" height="10" rx="1.75" />
      <rect x="3.5" y="13" width="7" height="7.5" rx="1.75" />
    </SidebarSvg>
  );
}

export function IconChat({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <path d="M5.5 16.5 4 20l3.6-1.4A8.5 8.5 0 1 0 5.5 16.5Z" />
      <path d="M9 11.25h6M9 14.25h3.5" />
    </SidebarSvg>
  );
}

export function IconProjects({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <path d="M4.5 8.5V7a2 2 0 0 1 2-2h3.2L12 7.5h5.5a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-11a2 2 0 0 1-2-2v-7.5a1.5 1.5 0 0 1 1.5-1.5Z" />
      <path d="M8.5 13.25h7M8.5 16h4.5" />
    </SidebarSvg>
  );
}

export function IconConnections({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <circle cx="7" cy="7" r="2.25" />
      <circle cx="17" cy="7" r="2.25" />
      <circle cx="12" cy="17" r="2.25" />
      <path d="M9 8.2 10.6 14.2M15 8.2l-1.6 6M9.1 7h5.8" />
    </SidebarSvg>
  );
}

export function IconSessions({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <circle cx="12" cy="12" r="8.25" />
      <path d="M12 7.75V12l3 2" />
    </SidebarSvg>
  );
}

export function IconEval({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <path d="M7 4.5h10a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-11a2 2 0 0 1 2-2Z" />
      <path d="M8.5 9h7M8.5 12.25h4.5M8.5 15.5l1.5 1.5 3-3" />
    </SidebarSvg>
  );
}

export function IconUsage({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <path d="M3.5 20.5h17" />
      <rect x="5" y="12" width="3.5" height="8.5" rx="1" />
      <rect x="10.25" y="7.5" width="3.5" height="13" rx="1" />
      <rect x="15.5" y="3.5" width="3.5" height="17" rx="1" />
    </SidebarSvg>
  );
}

export function IconSettings({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <circle cx="12" cy="12" r="2.75" />
      <path d="M12 3.75v1.8M12 18.45v1.8M4.95 7.05l1.27 1.27M17.78 15.68l1.27 1.27M3.75 12h1.8M18.45 12h1.8M4.95 16.95l1.27-1.27M17.78 8.32l1.27-1.27" />
    </SidebarSvg>
  );
}

export function IconSun({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <circle cx="12" cy="12" r="3.25" />
      <path d="M12 4.25v1.5M12 18.25v1.5M4.25 12h1.5M18.25 12h1.5M6.4 6.4l1.06 1.06M16.54 16.54l1.06 1.06M6.4 17.6l1.06-1.06M16.54 7.46l1.06-1.06" />
    </SidebarSvg>
  );
}

export function IconMoon({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <path d="M18.5 13.4A7.25 7.25 0 1 1 10.6 5.5 5.75 5.75 0 0 0 18.5 13.4Z" />
    </SidebarSvg>
  );
}

export function IconSignOut({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <path d="M10 4.75H7.25A2.5 2.5 0 0 0 4.75 7.25v9.5a2.5 2.5 0 0 0 2.5 2.5H10" />
      <path d="M14.5 8.5 18.25 12 14.5 15.5M18 12H9.75" />
    </SidebarSvg>
  );
}

export function IconPanelCollapse({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <rect x="3.75" y="4.75" width="16.5" height="14.5" rx="2.25" />
      <path d="M9.25 5v14M14.5 9.5 12 12l2.5 2.5" />
    </SidebarSvg>
  );
}

export function IconPanelExpand({ className, strokeWidth }: IconProps) {
  return (
    <SidebarSvg className={className} strokeWidth={strokeWidth}>
      <rect x="3.75" y="4.75" width="16.5" height="14.5" rx="2.25" />
      <path d="M9.25 5v14M12 9.5 14.5 12 12 14.5" />
    </SidebarSvg>
  );
}
