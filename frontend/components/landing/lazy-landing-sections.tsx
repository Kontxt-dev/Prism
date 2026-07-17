"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";

const ProblemSection = dynamic(() =>
  import("@/components/landing/problem-section").then((mod) => mod.ProblemSection),
  { ssr: false },
);
const FeaturesSection = dynamic(() =>
  import("@/components/landing/features-section").then((mod) => mod.FeaturesSection),
  { ssr: false },
);
const BentoSection = dynamic(() =>
  import("@/components/landing/bento-section").then((mod) => mod.BentoSection),
  { ssr: false },
);
const UseCasesSection = dynamic(() =>
  import("@/components/landing/use-cases-section").then((mod) => mod.UseCasesSection),
  { ssr: false },
);
const BenefitsSection = dynamic(() =>
  import("@/components/landing/benefits-section").then((mod) => mod.BenefitsSection),
  { ssr: false },
);
const PipelineSection = dynamic(() =>
  import("@/components/landing/pipeline-section").then((mod) => mod.PipelineSection),
  { ssr: false },
);
const IntegrationsSection = dynamic(() =>
  import("@/components/landing/integrations-section").then((mod) => mod.IntegrationsSection),
  { ssr: false },
);
const CTASection = dynamic(() =>
  import("@/components/landing/cta-section").then((mod) => mod.CTASection),
  { ssr: false },
);
const Footer = dynamic(() =>
  import("@/components/landing/footer").then((mod) => mod.Footer),
  { ssr: false },
);

export function LazyLandingSections() {
  const ref = useRef<HTMLDivElement | null>(null);
  const [shouldRender, setShouldRender] = useState(false);

  useEffect(() => {
    const target = ref.current;
    if (!target) return;

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setShouldRender(true);
          observer.disconnect();
        }
      },
      { rootMargin: "900px 0px" },
    );

    observer.observe(target);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={ref}>
      {shouldRender ? (
        <>
          <ProblemSection />
          <FeaturesSection />
          <BentoSection />
          <UseCasesSection />
          <BenefitsSection />
          <PipelineSection />
          <IntegrationsSection />
          <CTASection />
          <Footer />
        </>
      ) : (
        <div className="h-24" aria-hidden />
      )}
    </div>
  );
}
