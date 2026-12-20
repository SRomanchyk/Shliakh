import type { Metadata } from "next";
import Link from "next/link";
import Sidebar from "@/components/Sidebar";
import { LevelBadge, Star, num } from "@/components/CarrierBits";
import { carriers } from "@/data/demo";

export const metadata: Metadata = { title: "Перевізники — Шлях" };

export default function CarriersPage() {
  return (
    <div className="flex min-h-screen flex-col bg-neutral-50 text-neutral-900 md:flex-row">
      <Sidebar active="Перевізники" />
      <main className="min-w-0 flex-1 px-5 py-8 md:px-10">
        <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-700">Кабінет замовника</p>
        <h1 className="mt-1 text-3xl font-extrabold tracking-tight md:text-4xl">Перевізники</h1>
        <p className="mt-2 max-w-3xl text-neutral-600">
          На платформі працюють лише перевізники, які пройшли акредитацію. Документи й реєстри перевіряються щодня, і
          рівень автоматично знижується, якщо документ протермінований.
        </p>

        <ul className="mt-8 grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3">
          {carriers.map((c) => (
            <li key={c.slug}>
              <Link
                href={`/carriers/${c.slug}`}
                className="flex h-full flex-col gap-4 rounded-2xl border border-neutral-200 bg-white p-5 transition hover:-translate-y-0.5 hover:border-teal-300 hover:shadow-md motion-reduce:transition-none motion-reduce:hover:translate-y-0"
              >
                <div>
                  <h2 className="text-lg font-bold">{c.name}</h2>
                  <div className="mt-0.5 text-sm text-neutral-600">{c.region} · {c.bodies.join(", ").toLowerCase()}</div>
                </div>
                <LevelBadge carrier={c} />
                <dl className="mt-auto grid grid-cols-3 gap-2 border-t border-neutral-100 pt-4 text-sm">
                  <div>
                    <dt className="text-neutral-500">Рейтинг</dt>
                    <dd className="flex items-center gap-1 text-base font-bold"><Star />{num(c.rating)}</dd>
                  </div>
                  <div>
                    <dt className="text-neutral-500">Рейсів</dt>
                    <dd className="text-base font-bold">{c.tripsDone}</dd>
                  </div>
                  <div>
                    <dt className="text-neutral-500">Вчасно</dt>
                    <dd className="text-base font-bold">{c.onTimePct}%</dd>
                  </div>
                </dl>
              </Link>
            </li>
          ))}
        </ul>
      </main>
    </div>
  );
}
