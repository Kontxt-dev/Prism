"use client";

export function AmbientBackground() {
  return (
    <div className="pointer-events-none fixed inset-0 -z-10">
      <div className="absolute inset-0 bg-void" />
      <div className="absolute inset-0 bg-[radial-gradient(ellipse_80%_50%_at_50%_-15%,rgba(34,211,238,0.09),transparent_55%)]" />
      <div className="absolute -left-40 top-1/4 h-[500px] w-[500px] rounded-full bg-prism-cyan/[0.04] blur-[120px]" />
      <div className="absolute -right-40 top-1/3 h-[550px] w-[550px] rounded-full bg-prism-violet/[0.04] blur-[130px]" />
      <div
        className="absolute inset-0 opacity-[0.022]"
        style={{
          backgroundImage:
            "linear-gradient(rgba(255,255,255,.6) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,.6) 1px, transparent 1px)",
          backgroundSize: "72px 72px",
        }}
      />
      <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_center,transparent_0%,#030303_75%)]" />
    </div>
  );
}
