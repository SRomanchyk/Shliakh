import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import Sidebar from "@/components/Sidebar";
import CarrierTrips from "@/components/CarrierTrips";
import { LevelBadge, Star, Stars, num } from "@/components/CarrierBits";
import { carriers } from "@/data/demo";

export const metadata: Metadata = { title: "Профіль перевізника — Шлях" };

const levels = [
  { n: 1, name: "Зареєстрований", checks: "Вхід через КЕП, дані з ЄДР, санкції, податковий борг, банкрутство, суди", allows: "Переглядати заявки" },
  { n: 2, name: "Акредитований", checks: "Ліцензія, техпаспорти, посвідчення водіїв, поліси ОСЦПВ і відповідальності, банківський рахунок", allows: "Угоди з вантажем до 500 тис. грн" },
  { n: 3, name: "Перевірений партнер", checks: "20+ рейсів без претензій, вчасність від 95%, відеоверифікація, гарантійний депозит", allows: "Дорогі вантажі, пріоритет у видачі, швидші виплати" },
];

const registryChecks = [
  { name: "Підпис КЕП", result: "Дія.Підпис, чинний" },
  { name: "ЄДР", result: "Зареєстровано, не в стані припинення" },
  { name: "Санкційні списки", result: "Не знайдено" },
  { name: "Податковий борг", result: "Немає" },
  { name: "Банкрутство", result: "Справ немає" },
  { name: "Судові справи як відповідач", result: "Активних немає" },
];

const Check = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0f766e" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="mt-0.5 shrink-0">
    <circle cx="12" cy="12" r="9" />
    <path d="m8 12 3 3 5-6" />
  </svg>
);

const Warn = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#b45309" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="mt-0.5 shrink-0">
    <path d="M12 3 2 21h20z" />
    <path d="M12 10v4M12 17.5v.5" />
  </svg>
);

export default function CarrierPage({ params }: PageProps<"/carriers/[slug]">) {
  return (
    <div className="flex min-h-screen flex-col bg-neutral-50 text-neutral-900 md:flex-row">
      <Sidebar active="Перевізники" />
      <main className="min-w-0 flex-1 px-5 py-8 md:px-10">
        <Link href="/carriers" className="text-sm font-semibold text-teal-800 hover:underline">
          ← Перевізники
        </Link>
        <Suspense fallback={<p className="mt-8 text-neutral-600">Завантаження…</p>}>
          {params.then(({ slug }) => (
            <CarrierProfile slug={slug} />
          ))}
        </Suspense>
      </main>
    </div>
  );
}

function CarrierProfile({ slug }: { slug: string }) {
  const c = carriers.find((x) => x.slug === slug);
  if (!c) {
    return <h1 className="mt-6 text-2xl font-bold">Перевізника не знайдено</h1>;
  }
  const soonDocs = c.docs.filter((d) => d.status === "soon");

  return (
    <>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <h1 className="text-3xl font-extrabold tracking-tight md:text-4xl">{c.name}</h1>
        <LevelBadge carrier={c} />
      </div>
      <p className="mt-2 text-neutral-600">
        {c.code} · {c.region} · на платформі з {c.onPlatformSince}
      </p>

      {soonDocs.length > 0 && (
        <div role="status" className="mt-6 flex gap-3 rounded-2xl border border-amber-300 bg-amber-50 px-5 py-4">
          <Warn />
          <div>
            <div className="font-bold text-amber-900">Закінчується термін документа: {soonDocs.map((d) => d.name).join(", ")}</div>
            <div className="text-sm text-amber-900">
              Перевізнику надіслано нагадування. Якщо документ не оновлять до {soonDocs[0].validTo}, платформа автоматично
              знизить рівень і закриє доступ до нових заявок.
            </div>
          </div>
        </div>
      )}

      <dl className="mt-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="rounded-2xl border border-neutral-200 bg-white p-5">
          <dt className="text-sm text-neutral-600">Рейтинг</dt>
          <dd className="mt-1 flex items-center gap-2 text-3xl font-bold"><Star size={24} />{num(c.rating)}</dd>
        </div>
        <div className="rounded-2xl border border-neutral-200 bg-white p-5">
          <dt className="text-sm text-neutral-600">Рейсів на платформі</dt>
          <dd className="mt-1 text-3xl font-bold">{c.tripsDone}</dd>
        </div>
        <div className="rounded-2xl border border-neutral-200 bg-white p-5">
          <dt className="text-sm text-neutral-600">Вчасно доставлено</dt>
          <dd className="mt-1 text-3xl font-bold">{c.onTimePct}%</dd>
        </div>
        <div className="rounded-2xl border border-neutral-200 bg-white p-5">
          <dt className="text-sm text-neutral-600">Претензії</dt>
          <dd className="mt-1 text-3xl font-bold">{c.claims}</dd>
        </div>
      </dl>

      <section aria-labelledby="levels-title" className="mt-6 rounded-2xl border border-neutral-200 bg-white p-5">
        <h2 id="levels-title" className="text-xl font-bold">Рівень акредитації</h2>
        <ol className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
          {levels.map((l) => {
            const reached = c.level >= l.n;
            return (
              <li
                key={l.n}
                className={`rounded-xl p-4 ${reached ? "border-2 border-teal-600 bg-teal-50" : "border border-dashed border-neutral-300"}`}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={`flex size-7 items-center justify-center rounded-full text-sm font-bold ${
                      reached ? "bg-teal-700 text-white" : "bg-neutral-200 text-neutral-600"
                    }`}
                  >
                    {reached ? "✓" : l.n}
                  </span>
                  <span className="font-bold">{l.n}. {l.name}</span>
                  <span className="sr-only">{reached ? " — досягнуто" : " — ще не досягнуто"}</span>
                </div>
                <p className="mt-2 text-sm text-neutral-700">{l.checks}</p>
                <p className="mt-2 text-sm font-semibold text-neutral-900">Дозволено: {l.allows}</p>
              </li>
            );
          })}
        </ol>
      </section>

      <div className="mt-6 flex flex-wrap items-start gap-6">
        <section aria-labelledby="checks-title" className="min-w-0 flex-[1_1_360px] rounded-2xl border border-neutral-200 bg-white p-5">
          <h2 id="checks-title" className="text-xl font-bold">Автоматичні перевірки</h2>
          <p className="mt-1 text-sm text-neutral-500">Державні реєстри · остання перевірка сьогодні о 06:00</p>
          <ul className="mt-3">
            {registryChecks.map((r) => (
              <li key={r.name} className="flex gap-3 border-t border-neutral-100 py-3 first:border-0">
                <Check />
                <div>
                  <div className="font-semibold">{r.name}</div>
                  <div className="text-sm text-neutral-600">{r.result}</div>
                </div>
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="docs-title" className="min-w-0 flex-[1_1_420px] rounded-2xl border border-neutral-200 bg-white p-5">
          <h2 id="docs-title" className="text-xl font-bold">Перевірені документи</h2>
          <p className="mt-1 text-sm text-neutral-500">Перевіряє оператор платформи, терміни контролюються щодня</p>
          <ul className="mt-3">
            {c.docs.map((d) => (
              <li key={d.name} className="flex gap-3 border-t border-neutral-100 py-3 first:border-0">
                {d.status === "soon" ? <Warn /> : <Check />}
                <div className="min-w-0 flex-1">
                  <div className="font-semibold">{d.name}</div>
                  <div className="text-sm text-neutral-600">{d.detail}</div>
                </div>
                <div className={`shrink-0 text-right text-sm font-semibold ${d.status === "soon" ? "text-amber-800" : "text-neutral-700"}`}>
                  {d.validTo === null ? "Без терміну" : d.validTo === "безстрокова" ? "Безстрокова" : `до ${d.validTo}`}
                  {d.status === "soon" && <div className="text-xs">закінчується</div>}
                </div>
              </li>
            ))}
            <li className="flex gap-3 border-t border-neutral-100 py-3">
              <Check />
              <div className="min-w-0 flex-1">
                <div className="font-semibold">Техпаспорти авто і посвідчення водіїв</div>
                <div className="text-sm text-neutral-600">{c.fleet.length} авто · {c.driversCount} водіїв</div>
              </div>
            </li>
          </ul>
        </section>
      </div>

      <div className="mt-6 flex flex-wrap items-start gap-6">
        <section aria-labelledby="rating-title" className="min-w-0 flex-[1_1_360px] rounded-2xl border border-neutral-200 bg-white p-5">
          <h2 id="rating-title" className="text-xl font-bold">Рейтинг і відгуки</h2>
          <dl className="mt-3 flex flex-col gap-2">
            {[
              ["Вчасність", c.ratings.onTime],
              ["Стан вантажу", c.ratings.cargo],
              ["Комунікація", c.ratings.comms],
            ].map(([label, value]) => (
              <div key={label} className="flex items-center gap-3">
                <dt className="w-32 text-sm text-neutral-700">{label}</dt>
                <dd className="flex flex-1 items-center gap-3">
                  <span className="h-2 flex-1 overflow-hidden rounded-full bg-neutral-100">
                    <span className="block h-full rounded-full bg-teal-600" style={{ width: `${(Number(value) / 5) * 100}%` }} />
                  </span>
                  <span className="w-8 text-right text-sm font-bold">{num(Number(value))}</span>
                </dd>
              </div>
            ))}
          </dl>
          <ul className="mt-5 flex flex-col gap-4">
            {c.reviews.map((r) => (
              <li key={r.author + r.date} className="border-t border-neutral-100 pt-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold">{r.author}</span>
                  <Stars value={r.stars} />
                </div>
                <p className="mt-1 text-sm text-neutral-700">{r.text}</p>
                <div className="mt-1 text-xs text-neutral-500">{r.date} · після завершеного рейсу</div>
              </li>
            ))}
          </ul>
        </section>

        <div className="flex min-w-0 flex-[1_1_420px] flex-col gap-6">
          <section aria-labelledby="fleet-title" className="rounded-2xl border border-neutral-200 bg-white p-5">
            <h2 id="fleet-title" className="text-xl font-bold">Автопарк</h2>
            <ul className="mt-3">
              {c.fleet.map((t) => (
                <li key={t.plate} className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-100 py-3 first:border-0">
                  <div>
                    <div className="font-semibold">{t.model}</div>
                    <div className="text-sm text-neutral-600">{t.body} · до {t.capacityT} т</div>
                  </div>
                  <span className="rounded-md border border-neutral-300 px-2 py-1 font-mono text-sm">{t.plate}</span>
                </li>
              ))}
            </ul>
          </section>

          <section aria-labelledby="mytrips-title" className="rounded-2xl border border-neutral-200 bg-white p-5">
            <h2 id="mytrips-title" className="text-xl font-bold">Рейси з вами</h2>
            <CarrierTrips carrierName={c.name} />
          </section>
        </div>
      </div>
    </>
  );
}
