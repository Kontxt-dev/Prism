import { AmbientBackground } from "@/components/effects/ambient-background";
import { BenefitsSection } from "@/components/landing/benefits-section";
import { CTASection } from "@/components/landing/cta-section";
import { FeaturesSection } from "@/components/landing/features-section";
import { Footer } from "@/components/landing/footer";
import { HeroSection } from "@/components/landing/hero-section";
import { IntegrationsSection } from "@/components/landing/integrations-section";
import { Navbar } from "@/components/landing/navbar";
import { PipelineSection } from "@/components/landing/pipeline-section";
import { ProblemSection } from "@/components/landing/problem-section";
import { UseCasesSection } from "@/components/landing/use-cases-section";

export function LandingPage() {
  return (
    <>
      <AmbientBackground />
      <Navbar />
      <main>
        <HeroSection />
        <ProblemSection />
        <FeaturesSection />
        <UseCasesSection />
        <BenefitsSection />
        <PipelineSection />
        <IntegrationsSection />
        <CTASection />
      </main>
      <Footer />
    </>
  );
}
