import Link from "next/link";
import { navLinks, siteConfig } from "@/config/site";
import { Container } from "@/components/ui/container";
import { LogoMark } from "@/components/ui/logo";

export function Footer() {
  return (
    <footer className="relative border-t border-white/[0.06] py-14">
      <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/10 to-transparent" />
      <Container>
        <div className="grid gap-10 md:grid-cols-4">
          <div className="md:col-span-2">
            <Link href="/" className="inline-flex items-center gap-3">
              <LogoMark size="md" />
              <span className="font-display text-lg font-bold">{siteConfig.name}</span>
            </Link>
            <p className="body-lg mt-4 max-w-sm text-[15px]">{siteConfig.tagline}</p>
          </div>

          <div>
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Product</p>
            <ul className="mt-4 space-y-2.5">
              {navLinks.map((link) => (
                <li key={link.href}>
                  <a href={link.href} className="text-sm text-white/40 transition-colors hover:text-white/70">
                    {link.label}
                  </a>
                </li>
              ))}
            </ul>
          </div>

          <div>
            <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">Company</p>
            <ul className="mt-4 space-y-2.5">
              <li>
                <Link
                  href={siteConfig.waitlistPath}
                  className="text-sm text-white/40 transition-colors hover:text-white/70"
                >
                  Join the waitlist
                </Link>
              </li>
              <li>
                <a
                  href={`mailto:${siteConfig.contactEmail}`}
                  className="text-sm text-white/40 transition-colors hover:text-white/70"
                >
                  {siteConfig.contactEmail}
                </a>
              </li>
            </ul>
          </div>
        </div>

        <div className="mt-12 flex flex-col items-center justify-between gap-3 border-t border-white/[0.06] pt-8 sm:flex-row">
          <p className="font-mono text-[11px] text-white/28">
            © {new Date().getFullYear()} {siteConfig.name}. All rights reserved.
          </p>
          <p className="font-mono text-[11px] text-white/28">Kontxt remembers. Your AI executes.</p>
        </div>
      </Container>
    </footer>
  );
}
