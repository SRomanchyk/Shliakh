import Link from "next/link";

/** Будівельні блоки публічних сторінок: секції, списки з галочками, позначки стану, заклик до дії. */

export function Section({ id, tone = "white", eyebrow, title, lead, children }: {
  id?: string;
  tone?: "white" | "soft";
  eyebrow?: string;
  title: string;
  lead?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section id={id} className={`scroll-mt-16 py-14 md:py-20 ${tone === "soft" ? "bg-plum-light/50" : ""}`}>
      <div className="mx-auto max-w-6xl px-5">
        {eyebrow && <p className="pub-eyebrow">{eyebrow}</p>}
        <h2 className="pub-h2">{title}</h2>
        {lead && <p className="pub-lead mt-3 max-w-3xl">{lead}</p>}
        <div className="mt-8 md:mt-10">{children}</div>
      </div>
    </section>
  );
}

export function Hero({ eyebrow, title, lead, children, aside }: {
  eyebrow: string;
  title: React.ReactNode;
  lead: React.ReactNode;
  children?: React.ReactNode;
  aside?: React.ReactNode;
}) {
  return (
    <section className="bg-plum text-white">
      <div className={`mx-auto grid max-w-6xl items-center gap-10 px-5 py-14 md:py-20 ${aside ? "lg:grid-cols-[1.15fr_1fr]" : ""}`}>
        <div>
          <p className="text-[12px] font-semibold tracking-[0.14em] text-white/70 uppercase">{eyebrow}</p>
          <h1 className="mt-3 text-[30px] leading-tight font-bold tracking-tight md:text-[42px]">{title}</h1>
          <p className="mt-5 max-w-2xl text-[16px] leading-relaxed text-white/85 md:text-[17px]">{lead}</p>
          {children && <div className="mt-8 flex flex-wrap gap-3">{children}</div>}
        </div>
        {aside}
      </div>
    </section>
  );
}

export function Check() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="mt-0.5 shrink-0 text-teal">
      <path d="m5 12 5 5 9-10" />
    </svg>
  );
}

export function CheckList({ items }: { items: React.ReactNode[] }) {
  return (
    <ul className="flex flex-col gap-2.5">
      {items.map((item, i) => (
        <li key={i} className="flex gap-2.5">
          <Check />
          <span>{item}</span>
        </li>
      ))}
    </ul>
  );
}

/** Чесна позначка: що вже працює в кабінеті, а що поки готуємо (інтеграції після договорів). */
export function Status({ ready }: { ready: boolean }) {
  return ready ? (
    <span className="badge bg-teal-light text-teal-dark">Вже в кабінеті</span>
  ) : (
    <span className="badge bg-amber-100 text-amber-900">Готуємо підключення</span>
  );
}

export function Card({ title, children, status, href, cta }: {
  title: string;
  children: React.ReactNode;
  status?: boolean;
  href?: string;
  cta?: string;
}) {
  return (
    <div className="pub-card flex flex-col">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="text-[17px] font-semibold text-neutral-900">{title}</h3>
        {status !== undefined && <Status ready={status} />}
      </div>
      <div className="mt-2 flex-1 text-neutral-700">{children}</div>
      {href && cta && (
        <Link href={href} className="mt-4 font-semibold">{cta} →</Link>
      )}
    </div>
  );
}

export function Steps({ items }: { items: { title: string; text: string }[] }) {
  return (
    <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {items.map((s, i) => (
        <li key={s.title} className="pub-card">
          <span className="flex size-9 items-center justify-center rounded-full bg-plum text-[15px] font-bold text-white">
            {i + 1}
          </span>
          <h3 className="mt-4 text-[16px] font-semibold">{s.title}</h3>
          <p className="mt-1.5 text-neutral-700">{s.text}</p>
        </li>
      ))}
    </ol>
  );
}

export function CtaBand({ title, text }: { title: string; text: string }) {
  return (
    <section className="bg-teal text-white">
      <div className="mx-auto flex max-w-6xl flex-col items-start gap-5 px-5 py-12 md:flex-row md:items-center md:justify-between">
        <div>
          <h2 className="text-[24px] font-bold tracking-tight">{title}</h2>
          <p className="mt-2 max-w-2xl text-white/85">{text}</p>
        </div>
        <div className="flex flex-wrap gap-3">
          <Link href="/register" className="pub-btn-light">Зареєструвати компанію</Link>
          <Link href="/login" className="pub-btn-outline">Увійти</Link>
        </div>
      </div>
    </section>
  );
}
