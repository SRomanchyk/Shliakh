"use client";

import Link from "next/link";
import { formatUah } from "@/data/demo";
import { useAllTrips } from "@/lib/demoStore";
import { statusChipClass } from "@/lib/tripView";

/** Рейси цього перевізника з вами — з пам’яті прототипу, тож видно і щойно створені */
export default function CarrierTrips({ carrierName }: { carrierName: string }) {
  const trips = useAllTrips().filter((t) => t.carrier === carrierName);

  if (trips.length === 0) {
    return <p className="mt-3 text-sm text-neutral-600">Ви ще не працювали з цим перевізником.</p>;
  }

  return (
    <ul className="mt-3">
      {trips.map((t) => (
        <li key={t.id} className="border-t border-neutral-100 first:border-0">
          <Link href={`/trips/${t.id}`} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-3 hover:bg-neutral-50">
            <span className="w-12 font-semibold">№{t.id}</span>
            <span className="min-w-40 flex-1 font-medium">{t.from} → {t.to}</span>
            <span className={`rounded-full px-3 py-1 text-xs font-semibold ${statusChipClass[t.status]}`}>{t.status}</span>
            <span className="w-28 text-right font-semibold">{formatUah(t.freightUah)}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
