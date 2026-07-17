export function HeroBackground() {
  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden>
      <div className="absolute inset-x-0 top-0 h-[520px] bg-[radial-gradient(ellipse_90%_70%_at_50%_-10%,rgba(59,130,246,0.14),transparent_62%)]" />
      <div className="absolute -left-32 top-20 h-[420px] w-[420px] rounded-full bg-kontxt-lightBlue/[0.07] blur-[100px]" />
      <div className="absolute -right-24 top-32 h-[380px] w-[380px] rounded-full bg-kontxt-blue/[0.06] blur-[90px]" />
      <div className="absolute inset-x-0 top-[42%] h-px bg-gradient-to-r from-transparent via-white/[0.07] to-transparent" />
      <div className="absolute inset-x-0 bottom-0 h-40 bg-gradient-to-t from-void to-transparent" />
    </div>
  );
}
