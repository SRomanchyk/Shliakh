"use client";

import { useEffect, useMemo } from "react";
import Link from "next/link";
import MapView, { type MapMarker } from "@/components/MapView";
import { Badge, ControlPanel, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import type { Trip } from "@/lib/types";

/** З-4 / В-2 / О-2. Машини в роботі на карті; оновлюється раз на хвилину. */
export default function MapPageView() {
  const { data, error, loading, reload } = useApi<Trip[]>("trips?status=loading,in_transit,unloading");

  useEffect(() => {
    const timer = setInterval(reload, 60_000);
    return () => clearInterval(timer);
  }, [reload]);

  const trips = useMemo(() => [...(data ?? [])].sort((a, b) => (a.eta ?? "9").localeCompare(b.eta ?? "9")), [data]);
  const markers = useMemo<MapMarker[]>(
    () =>
      trips
        .filter((t) => t.position)
        .map((t) => ({
          lat: t.position!.lat,
          lng: t.position!.lng,
          kind: "truck" as const,
          label: `${t.ttn_number} · ${t.tractor.plate}${t.eta ? ` · прибуття ≈ ${fmtDateTime(t.eta)}` : ""}`,
          href: `/cabinet/trips/${t.id}`,
        })),
    [trips],
  );

  return (
    <>
      <ControlPanel title="Машини на карті">
        <span className="text-[12px] text-quiet">оновлюється щохвилини</span>
        <button className="btn-secondary" onClick={reload}>Оновити</button>
      </ControlPanel>
      <Loading error={error} loading={loading && !data} />
      {data && (
        <div className="grid gap-4 p-3 sm:p-4 lg:grid-cols-[minmax(0,1fr)_360px]">
          <MapView markers={markers} height={560} />
          <section className="sheet p-0">
            <h2 className="border-b border-line px-3 py-2 text-[13px] font-semibold text-plum">У роботі: {trips.length}</h2>
            {trips.length === 0 ? (
              <Empty>Зараз жодна машина не в дорозі.</Empty>
            ) : (
              <ul className="divide-y divide-line">
                {trips.map((t) => (
                  <li key={t.id} className="px-3 py-2 pointer-coarse:py-3">
                    <div className="flex items-center justify-between gap-2">
                      <Link href={`/cabinet/trips/${t.id}`} className="font-semibold">{t.ttn_number}</Link>
                      <Badge code={t.status}>{t.status_display}</Badge>
                    </div>
                    <div className="text-[12px]">{t.order.from} → {t.order.to}</div>
                    <div className="text-[12px] text-quiet">
                      {t.tractor.plate} · {t.carrier.title}
                      {t.eta && ` · прибуття ≈ ${fmtDateTime(t.eta)}`}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </>
  );
}
