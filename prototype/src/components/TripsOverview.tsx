"use client";

import TripsTable from "@/components/TripsTable";
import { formatUah } from "@/data/demo";
import { clearLastCreated, useAllTrips, useDemoState } from "@/lib/demoStore";

export default function TripsOverview() {
  const trips = useAllTrips();
  const { lastCreatedId } = useDemoState();
  const created = trips.find((t) => t.id === lastCreatedId);

  const active = trips.filter((t) => t.status !== "Доставлено");
  const onRoad = trips.filter((t) => t.status === "В дорозі").length;
  const waiting = trips.filter((t) => t.status === "Очікує пропозицій" || t.status === "Підпис договору").length;
  const reserved = active
    .filter((t) => t.status === "Завантаження" || t.status === "В дорозі")
    .reduce((sum, t) => sum + t.freightUah, 0);

  const stats = [
    { label: "Активні рейси", value: String(active.length) },
    { label: "В дорозі зараз", value: String(onRoad) },
    { label: "Потребують вашої дії", value: String(waiting) },
    { label: "Зарезервовано до доставки", value: formatUah(reserved) },
  ];

  return (
    <>
      {created && (
        <div role="status" className="mt-6 flex flex-wrap items-center gap-4 rounded-2xl border border-teal-300 bg-teal-50 px-5 py-4">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#0f766e" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d="m8 12 3 3 5-6" />
          </svg>
          <div className="min-w-0 flex-1">
            <div className="font-bold text-neutral-900">Рейс №{created.id} створено</div>
            <div className="text-sm text-neutral-700">
              {created.carrier} отримав договір-заявку. Після підпису обома сторонами відкриється трекінг авто.
            </div>
          </div>
          <button
            type="button"
            onClick={clearLastCreated}
            className="min-h-10 rounded-full border border-neutral-300 bg-white px-4 text-sm font-semibold hover:border-neutral-900"
          >
            Зрозуміло
          </button>
        </div>
      )}

      <dl className="mt-8 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {stats.map((s) => (
          <div key={s.label} className="rounded-2xl border border-neutral-200 bg-white p-5">
            <dt className="text-sm text-neutral-600">{s.label}</dt>
            <dd className="mt-1 text-3xl font-bold tracking-tight">{s.value}</dd>
          </div>
        ))}
      </dl>

      <TripsTable trips={trips} highlightId={lastCreatedId} />
    </>
  );
}
