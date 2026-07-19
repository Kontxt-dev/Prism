import { AmbientBackground } from "@/components/effects/ambient-background";
import { HeroSection } from "@/components/landing/hero-section";
import { LazyLandingSections } from "@/components/landing/lazy-landing-sections";
import { Navbar } from "@/components/landing/navbar";

export function LandingPage() {
  return (
    <>
      <AmbientBackground />
      <Navbar />
      <main>
        <HeroSection />
        <LazyLandingSections />
      </main>
    </>
  );
}
