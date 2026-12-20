"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { TRIP_STATUSES, formatUah, type Trip, type TripStatus } from "@/data/demo";
import { statusChipClass as statusStyle } from "@/lib/tripView";

type Filter = "Усі" | TripStatus;

export default function TripsTable({ trips, highlightId }: { trips: Trip[]; highlightId?: string | null }) {
  const router = useRouter();
  const [filter, setFilter] = useState<Filter>("Усі");
  const filters: Filter[] = ["Усі", ...TRIP_STATUSES];
  const shown = filter === "Усі" ? trips : trips.filter((t) => t.status === filter);
  const count = (f: Filter) => (f === "Усі" ? trips.length : trips.filter((t) => t.status === f).length);

  return (
    <section aria-labelledby="trips-title" className="mt-8">
      <h2 id="trips-title" className="sr-only">Список рейсів</h2>
      <div role="group" aria-label="Фільтр за статусом" className="flex flex-wrap gap-2">
        {filters.map((f) => (
          <button
            key={f}
            type="button"
            aria-pressed={filter === f}
            onClick={() => setFilter(f)}
            className={`min-h-10 rounded-full px-4 text-sm font-semibold transition-colors ${
              filter === f
                ? "bg-neutral-900 text-white"
                : "border border-neutral-300 bg-white text-neutral-800 hover:border-neutral-900"
            }`}
          >
            {f} <span className={filter === f ? "text-teal-300" : "text-neutral-500"}>{count(f)}</span>
          </button>
        ))}
      </div>

      <div className="mt-4 overflow-x-auto rounded-2xl border border-neutral-200 bg-white">
        <table className="w-full min-w-[900px] text-left text-sm">
          <thead>
            <tr className="border-b border-neutral-200 text-xs uppercase tracking-wider text-neutral-500">
              <th scope="col" className="px-5 py-3 font-semibold">№</th>
              <th scope="col" className="px-5 py-3 font-semibold">Маршрут</th>
              <th scope="col" className="px-5 py-3 font-semibold">Вантаж</th>
              <th scope="col" className="px-5 py-3 font-semibold">Перевізник</th>
              <th scope="col" className="px-5 py-3 font-semibold">Статус</th>
              <th scope="col" className="px-5 py-3 font-semibold">Прибуття</th>
              <th scope="col" className="px-5 py-3 text-right font-semibold">Фрахт</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((t) => (
              <tr
                key={t.id}
                onClick={() => router.push(`/trips/${t.id}`)}
                className={`cursor-pointer border-b border-neutral-100 last:border-0 ${t.id === highlightId ? "bg-teal-50" : "hover:bg-neutral-50"}`}
              >
                <th scope="row" className="px-5 py-4 font-semibold text-neutral-900">
                  {t.id}
                  {t.id === highlightId && (
                    <div className="mt-1 whitespace-nowrap text-[11px] font-semibold text-teal-800">створено щойно</div>
                  )}
                </th>
                <td className="px-5 py-4">
                  <Link href={`/trips/${t.id}`} className="font-semibold text-neutral-900 underline-offset-2 hover:underline">
                    {t.from} → {t.to}
                  </Link>
                  <div className="text-xs text-neutral-500">{t.distanceKm} км</div>
                </td>
                <td className="px-5 py-4">
                  <div className="text-neutral-900">{t.cargo}</div>
                  <div className="text-xs text-neutral-500">{t.weightT} т · {t.body}</div>
                </td>
                <td className="px-5 py-4 text-neutral-800">
                  {t.carrier ?? <span className="text-neutral-500">Ще не обрано</span>}
                </td>
                <td className="px-5 py-4">
                  <span className={`inline-flex h-7 items-center whitespace-nowrap rounded-full px-3 text-xs font-semibold ${statusStyle[t.status]}`}>
                    {t.status}
                  </span>
                </td>
                <td className="px-5 py-4">
                  <div className="font-semibold text-neutral-900">{t.arrival}</div>
                  <div className="text-xs text-neutral-500">{t.arrivalNote}</div>
                </td>
                <td className="px-5 py-4 text-right font-semibold text-neutral-900">{formatUah(t.freightUah)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
