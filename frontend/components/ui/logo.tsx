import Image, { type ImageProps } from "next/image";
import { siteConfig } from "@/config/site";
import { cn } from "@/lib/utils";

const sizes = {
  sm: { box: "h-9 w-9 rounded-lg", img: 28 },
  md: { box: "h-10 w-10 rounded-lg", img: 32 },
  lg: { box: "h-11 w-11 rounded-xl", img: 36 },
} as const;

type LogoMarkProps = {
  size?: keyof typeof sizes;
  className?: string;
  priority?: boolean;
};

/** Minimal logo tile — white surface matches logo art */
export function LogoMark({ size = "sm", className, priority }: LogoMarkProps) {
  const s = sizes[size];

  return (
    <div
      className={cn(
        "logo-mark flex shrink-0 items-center justify-center overflow-hidden border border-line/80 bg-white shadow-card",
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
