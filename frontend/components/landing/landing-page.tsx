import { AmbientBackground } from "@/components/effects/ambient-background";
import { CTASection } from "@/components/landing/cta-section";
import { FeaturesSection } from "@/components/landing/features-section";
import { Footer } from "@/components/landing/footer";
import { HeroSection } from "@/components/landing/hero-section";
import { IntegrationsSection } from "@/components/landing/integrations-section";
import { Navbar } from "@/components/landing/navbar";
import { PipelineSection } from "@/components/landing/pipeline-section";

export function LandingPage() {
  return (
    <>
      <AmbientBackground />
      <Navbar />
      <main>
        <HeroSection />
        <FeaturesSection />
        <PipelineSection />
        <IntegrationsSection />
        <CTASection />
      </main>
      <Footer />
    </>
  );
}
