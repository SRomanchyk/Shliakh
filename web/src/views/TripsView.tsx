"use client";

import { useState } from "react";
import TripsTable from "@/components/TripsTable";
import { ControlPanel, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { Company, Trip } from "@/lib/types";

const FILTERS = {
  active: { label: "У роботі", statuses: ["loading", "in_transit", "unloading"] },
  planned: { label: "Заплановані", statuses: ["planned"] },
  delivered: { label: "Доставлені", statuses: ["delivered"] },
  problems: { label: "Скасовані й спори", statuses: ["cancelled", "dispute"] },
  all: { label: "Усі", statuses: null },
} as const;
type FilterKey = keyof typeof FILTERS;

function title(c: Company): string {
  if (c.is_customer || c.is_carrier) return c.is_carrier && !c.is_customer ? "Мої рейси" : "Рейси";
  if (c.is_shipper && c.is_consignee) return "Машини на завантаження й вивантаження";
  return c.is_shipper ? "Машини на завантаження" : "Машини, що їдуть до мене";
}

/** Р-3 (перевізник), В-2 (відправник), О-2 (одержувач); замовник бачить усі рейси своїх замовлень. */
export default function TripsView() {
  const { company } = useSession();
  const { data, error, loading } = useApi<Trip[]>("trips");
  const [filter, setFilter] = useState<FilterKey>("active");
  const [query, setQuery] = useState("");

  const inFilter = (t: Trip, k: FilterKey) => {
    const s = FILTERS[k].statuses as readonly string[] | null;
    return !s || s.includes(t.status);
  };
  const q = query.trim().toLowerCase();
  const trips = (data ?? []).filter(
    (t) =>
      inFilter(t, filter) &&
      (!q ||
        `${t.ttn_number} ${t.tractor.plate} ${t.trailer?.plate ?? ""} ${t.driver?.name ?? ""} ${t.order.cargo_name} ${t.carrier.title}`
          .toLowerCase()
          .includes(q)),
  );
  // Активні — спершу ті, що прибувають раніше; решта — найновіші вгорі (так віддає сервер).
  if (filter === "active") trips.sort((a, b) => (a.eta ?? "9").localeCompare(b.eta ?? "9"));

  return (
    <>
      <ControlPanel title={title(company)}>
        <input
          type="search"
          placeholder="Пошук: ТТН, номер авто, водій…"
          aria-label="Пошук рейсів"
          className="field w-full sm:w-64"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {/* Звіт CSV з тим самим фільтром і пошуком: UTF-8 з BOM, «;», десяткова кома — відкривається в Excel */}
        <a
          className="btn-secondary whitespace-nowrap"
          download
          href={`/api/reports/trips?${new URLSearchParams({ status: (FILTERS[filter].statuses ?? []).join(","), q: query.trim() })}`}
        >
          Вивантажити в Excel (CSV)
        </a>
      </ControlPanel>
      <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="group" aria-label="Фільтр рейсів">
        {(Object.keys(FILTERS) as FilterKey[]).map((k) => (
          <button
            key={k}
            aria-pressed={filter === k}
            onClick={() => setFilter(k)}
            className={`-mb-px shrink-0 border-b-2 px-3 py-1.5 text-[13px] whitespace-nowrap pointer-coarse:py-2.5 ${filter === k ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {FILTERS[k].label} <span className="text-quiet">{(data ?? []).filter((t) => inFilter(t, k)).length}</span>
          </button>
        ))}
      </div>
      <Loading error={error} loading={loading && !data} />
      {data && (trips.length ? <TripsTable trips={trips} /> : <Empty>Немає рейсів за цим фільтром.</Empty>)}
    </>
  );
}
