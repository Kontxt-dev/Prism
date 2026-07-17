import type { Metadata } from "next";
import { WaitlistForm } from "@/components/landing/waitlist-form";

export const metadata: Metadata = {
  title: "Join the waitlist — Kontxt",
  description:
    "Get early access to Kontxt — the brain that remembers everything across your dev stack.",
};

export default function WaitlistPage() {
  return <WaitlistForm />;
}
