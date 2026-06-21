"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Menu, X } from "lucide-react";
import { useAuth } from "@/components/providers/auth-provider";
import { navLinks, siteConfig } from "@/config/site";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import { LogoMark } from "@/components/ui/logo";
import { cn } from "@/lib/utils";

export function Navbar() {
  const { user, loading } = useAuth();
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 12);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <header
      className={cn(
        "fixed inset-x-0 top-0 z-50 transition-all duration-500 ease-premium",
        scrolled ? "py-2" : "py-4",
      )}
    >
      <Container>
        <nav
          className={cn(
            "flex items-center justify-between rounded-2xl px-4 py-2.5 sm:px-5",
            scrolled ? "glass-strong shadow-[0_8px_40px_rgba(0,0,0,0.4)]" : "glass",
          )}
        >
          <Link href="/" className="group flex items-center gap-3">
            <LogoMark size="sm" priority />
            <span className="font-display text-base font-bold tracking-tight">{siteConfig.name}</span>
          </Link>

          <div className="hidden items-center gap-1 md:flex">
            {navLinks.map((link) => (
              <a
                key={link.href}
                href={link.href}
                className="rounded-lg px-3.5 py-2 text-[13px] text-white/50 transition-colors hover:bg-white/[0.04] hover:text-white"
              >
                {link.label}
              </a>
            ))}
          </div>

          <div className="hidden items-center gap-2 md:flex">
            {!loading && user ? (
              <Link href="/app">
                <Button className="bg-white text-void hover:bg-white/90">Open app</Button>
              </Link>
            ) : (
              <>
                <Link href="/login">
                  <Button className="glass text-white/70 hover:text-white">Sign in</Button>
                </Link>
                <Link href="/signup">
                  <Button className="bg-white text-void hover:bg-white/90">Get started</Button>
                </Link>
              </>
            )}
          </div>

          <button
            type="button"
            className="flex h-10 w-10 items-center justify-center rounded-xl glass md:hidden"
            onClick={() => setOpen((v) => !v)}
            aria-label="Menu"
          >
            {open ? <X size={18} /> : <Menu size={18} />}
          </button>
        </nav>

        {open && (
          <div className="mt-2 space-y-1 rounded-2xl glass-strong p-3 md:hidden">
            {navLinks.map((link) => (
              <a
                key={link.href}
                href={link.href}
                onClick={() => setOpen(false)}
                className="block rounded-xl px-4 py-3 text-sm text-white/60 hover:bg-white/[0.04]"
              >
                {link.label}
              </a>
            ))}
            {!loading && user ? (
              <Link href="/app" onClick={() => setOpen(false)}>
                <Button className="mt-2 w-full bg-white text-void">Open app</Button>
              </Link>
            ) : (
              <>
                <Link href="/login" onClick={() => setOpen(false)}>
                  <Button className="mt-2 w-full glass text-white/70">Sign in</Button>
                </Link>
                <Link href="/signup" onClick={() => setOpen(false)}>
                  <Button className="w-full bg-white text-void">Get started</Button>
                </Link>
              </>
            )}
          </div>
        )}
      </Container>
    </header>
  );
}
