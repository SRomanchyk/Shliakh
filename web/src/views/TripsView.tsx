"use client";

import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import TripsTable from "@/components/TripsTable";
import { ControlPanel, DateRange, Empty, LoadMore, Loading } from "@/components/ui";
import { type Page, useDebounced, usePagedList, withParams } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { Company, Trip } from "@/lib/types";

/** Вкладки: статуси рейсу або позначка (flag). Спір — позначка, а не статус (рішення 29.12.2026):
 *  рейс зі спором видно і в своїй вкладці за статусом, і у вкладці «Зі спором». */
type Filter = { label: string; statuses: readonly string[] | null; flag?: "dispute" | "incident" };
const FILTERS = {
  active: { label: "У роботі", statuses: ["loading", "in_transit", "unloading"] },
  planned: { label: "Заплановані", statuses: ["planned"] },
  delivered: { label: "Доставлені", statuses: ["delivered"] },
  disputes: { label: "Зі спором", statuses: null, flag: "dispute" },
  incidents: { label: "Інциденти", statuses: null, flag: "incident" },
  cancelled: { label: "Скасовані", statuses: ["cancelled"] },
  all: { label: "Усі", statuses: null },
  // Історія відправника: машини, що вже виїхали з його точок (вага й ТТН для звірки, без карти)
  shipped: { label: "Відвантажено", statuses: null },
} satisfies Record<string, Filter>;
type FilterKey = keyof typeof FILTERS;

function title(c: Company): string {
  if (c.is_customer || c.is_carrier) return c.is_carrier && !c.is_customer ? "Мої рейси" : "Рейси";
  if (c.is_shipper && c.is_consignee) return "Машини на завантаження й вивантаження";
  return c.is_shipper ? "Машини на завантаження" : "Машини, що їдуть до мене";
}

type Counts = { status_counts: Record<string, number>; flag_counts?: { dispute: number; incident: number } };

/** Скільки рейсів у вкладці — з лічильників сервера (по всіх рейсах пошуку, а не лише завантажених). */
function tabCount(data: Counts | undefined, k: FilterKey): number | null {
  if (!data || k === "shipped") return null; // інший набір рейсів: лічильник — лише коли вкладка відкрита
  const f: Filter = FILTERS[k];
  if (f.flag) return data.flag_counts?.[f.flag] ?? null;
  const s = f.statuses;
  return Object.entries(data.status_counts).reduce((sum, [code, n]) => (!s || s.includes(code) ? sum + n : sum), 0);
}

/** Р-3 (перевізник), В-2 (відправник), О-2 (одержувач); замовник бачить усі рейси своїх замовлень.
 *  Пошук, фільтри й сторінки — на сервері (тисячі рейсів за сезон). */
export default function TripsView() {
  const { company } = useSession();
  const [filter, setFilter] = useState<FilterKey>("active");
  const [query, setQuery] = useState("");
  const [range, setRange] = useState({ from: "", to: "" });
  const q = useDebounced(query.trim());
  const current: Filter = FILTERS[filter];
  const statuses = current.statuses;
  const flags = { dispute: current.flag === "dispute" ? 1 : null, incident: current.flag === "incident" ? 1 : null };
  // «Рейси» відправника — машини, що ще не виїхали від нього; після «Завантажено» — у вкладці «Відвантажено»
  const tabs = (Object.keys(FILTERS) as FilterKey[]).filter((k) => k !== "shipped" || (company.is_shipper && !company.is_customer));
  const scope = filter === "shipped" ? "shipped" : null;
  // Активні — спершу ті, що прибувають раніше; решта — найновіші вгорі.
  const path = withParams("trips", {
    status: statuses?.join(","),
    q,
    date_from: range.from,
    date_to: range.to,
    ...flags,
    sort: filter === "active" ? "eta" : null,
    scope,
  });
  const list = usePagedList<Trip, Page<Trip, Counts>>(path);
  const counts = list.data ?? undefined;

  return (
    <>
      <ControlPanel title={title(company)}>
        <input
          type="search"
          placeholder="Пошук: ТТН, номер авто, водій, № замовлення…"
          aria-label="Пошук рейсів"
          className="field w-full sm:w-64"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <DateRange label="Завантаження" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
        {/* Реєстр рейсів в Excel з тими самими фільтрами, що на екрані */}
        <ExcelLink report="trips" params={{ status: statuses?.join(","), q, date_from: range.from, date_to: range.to, ...flags, scope }} />
        {/* переадресація: реєстр запитів на зміну рейсу (заміни, скасування, переадресації, переїзди) */}
        <ExcelLink report="changes" label="Запити на зміну" params={{ date_from: range.from, date_to: range.to }} />
      </ControlPanel>
      <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="group" aria-label="Фільтр рейсів">
        {tabs.map((k) => (
          <button
            key={k}
            aria-pressed={filter === k}
            onClick={() => setFilter(k)}
            className={`-mb-px shrink-0 border-b-2 px-3 py-1.5 text-[13px] whitespace-nowrap pointer-coarse:py-2.5 ${filter === k ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {FILTERS[k].label} <span className="text-quiet">{k === "shipped" ? (filter === k ? list.data?.count ?? "" : "") : tabCount(counts, k) ?? ""}</span>
          </button>
        ))}
      </div>
      <Loading error={list.error} loading={list.loading && !list.data} />
      {list.data &&
        (list.rows.length ? (
          <div className={list.loading ? "opacity-60" : ""}>
            <TripsTable trips={list.rows} />
            <LoadMore shown={list.rows.length} total={list.count} hasMore={list.hasMore} loading={list.loading} onMore={list.more} />
          </div>
        ) : (
          <Empty>{list.loading ? "Завантаження…" : "Немає рейсів за цим фільтром."}</Empty>
        ))}
    </>
  );
}
