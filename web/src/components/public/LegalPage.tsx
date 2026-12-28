import Link from "next/link";

/** П-7. Каркас правової сторінки: перелік розділів і що має бути в кожному — без юридичного тексту.
 *  Текст готує юрист; коли він буде, кожен розділ отримає `children` замість опису. */

export type LegalSection = { id: string; title: string; about: string };

export const LEGAL_PAGES = [
  { href: "/legal/offer", label: "Оферта платформи" },
  { href: "/legal/privacy", label: "Політика персональних даних" },
  { href: "/legal/disputes", label: "Правила розгляду спорів" },
];

export default function LegalPage({ title, lead, sections, current }: {
  title: string;
  lead: string;
  sections: LegalSection[];
  current: string;
}) {
  return (
    <div className="mx-auto max-w-6xl px-5 py-10 md:py-14">
      <p className="pub-eyebrow">Правові документи</p>
      <h1 className="pub-h2">{title}</h1>
      <p className="pub-lead mt-3 max-w-3xl">{lead}</p>

      <div role="note" className="mt-6 max-w-3xl rounded-xl border-2 border-amber-300 bg-amber-50 p-4 text-amber-950">
        <p className="font-semibold">Чернетка — текст готує юрист</p>
        <p className="mt-1 text-[14px]">
          Тут поки лише структура документа: які розділи в ньому будуть і про що кожен. Це не юридичний текст і не
          умови користування — чинну редакцію опублікуємо на цій сторінці.
        </p>
      </div>

      <div className="mt-10 grid gap-10 lg:grid-cols-[240px_1fr]">
        <nav aria-label="Правові документи" className="text-[14px] lg:sticky lg:top-20 lg:self-start">
          <ul className="flex flex-col gap-1">
            {LEGAL_PAGES.map((p) => (
              <li key={p.href}>
                <Link
                  href={p.href}
                  aria-current={p.href === current ? "page" : undefined}
                  className={`block rounded-md px-3 py-2 ${p.href === current ? "bg-plum-light font-semibold text-plum" : "text-neutral-700 hover:bg-teal-light hover:text-teal-dark"}`}
                >
                  {p.label}
                </Link>
              </li>
            ))}
          </ul>
          <h2 className="mt-6 px-3 text-[12px] font-semibold tracking-[0.1em] text-quiet uppercase">Розділи</h2>
          <ol className="mt-2 flex flex-col gap-1 px-3 text-[13px]">
            {sections.map((s, i) => (
              <li key={s.id}><a href={`#${s.id}`}>{i + 1}. {s.title}</a></li>
            ))}
          </ol>
        </nav>

        <ol className="flex max-w-3xl flex-col gap-4">
          {sections.map((s, i) => (
            <li key={s.id} id={s.id} className="pub-card scroll-mt-20">
              <h2 className="text-[18px] font-semibold text-neutral-900">{i + 1}. {s.title}</h2>
              <p className="mt-2 text-neutral-600">
                <span className="badge mr-2 bg-amber-100 text-amber-900">Що буде в розділі</span>
                {s.about}
              </p>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
