import Image, { type ImageProps } from "next/image";
import { siteConfig } from "@/config/site";
import { cn } from "@/lib/utils";

const sizes = {
  sm: { box: "h-10 w-10 rounded-[10px]", img: 32 },
  md: { box: "h-11 w-11 rounded-xl", img: 36 },
  lg: { box: "h-12 w-12 rounded-xl", img: 40 },
} as const;

type LogoMarkProps = {
  size?: keyof typeof sizes;
  className?: string;
  priority?: boolean;
};

/** Minimal logo tile — white surface matches L1.png */
export function LogoMark({ size = "sm", className, priority }: LogoMarkProps) {
  const s = sizes[size];

  return (
    <div
      className={cn(
        "logo-mark flex shrink-0 items-center justify-center overflow-hidden border border-white/10 bg-white",
        s.box,
        className,
      )}
    >
      <Image
        src="/logo.png"
        alt={siteConfig.name}
        width={s.img}
        height={s.img}
        priority={priority}
        className="h-full w-full object-cover"
      />
    </div>
  );
}

/** Raw logo image — prefer LogoMark for UI surfaces */
export function Logo({ className, alt, ...props }: Omit<ImageProps, "src"> & { alt?: string }) {
  return (
    <Image
      src="/logo.png"
      alt={alt ?? siteConfig.name}
      className={cn("object-contain", className)}
      {...props}
    />
  );
}
