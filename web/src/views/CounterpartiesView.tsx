"use client";

import Link from "next/link";
import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import { RatingBadge } from "@/components/Reviews";
import { ControlPanel, Empty, LoadMore, Loading } from "@/components/ui";
import { type Page, useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { Counterparty, Role } from "@/lib/types";

const FILTERS: { key: Role | "all"; label: string }[] = [
  { key: "all", label: "Усі" },
  { key: "customer", label: "Замовники" },
  { key: "carrier", label: "Перевізники" },
  { key: "shipper", label: "Відправники" },
  { key: "consignee", label: "Одержувачі" },
];
type FilterKey = (typeof FILTERS)[number]["key"];

/** С-5. Компанії, з якими моя компанія має договір-заявку або рейс (лише пропозиція — не рахується). */
export default function CounterpartiesView() {
  const [filter, setFilter] = useState<FilterKey>("all");
  const [query, setQuery] = useState("");
  const q = useDebounced(query.trim());
  const list = usePagedList<Counterparty, Page<Counterparty, { role_counts: Record<FilterKey, number> }>>(
    withParams("counterparties", { role: filter === "all" ? null : filter, q }),
  );
  const { error, loading } = list;
  const data = list.data;
  const rows = list.rows;
  const tabCount = (k: FilterKey) => data?.role_counts[k] ?? "";

  return (
    <>
      <ControlPanel title="Контрагенти">
        <input
          type="search"
          placeholder="Пошук: назва, код, телефон…"
          aria-label="Пошук контрагентів"
          className="field w-full sm:w-64"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <ExcelLink report="counterparties" params={{ role: filter === "all" ? null : filter, q }} />
      </ControlPanel>
      <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="group" aria-label="Фільтр за роллю">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            aria-pressed={filter === f.key}
            onClick={() => setFilter(f.key)}
            className={`-mb-px shrink-0 border-b-2 px-3 py-1.5 text-[13px] whitespace-nowrap pointer-coarse:py-2.5 ${filter === f.key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {f.label} <span className="text-quiet">{tabCount(f.key)}</span>
          </button>
        ))}
      </div>
      <Loading error={error} loading={loading && !data} />
      {data &&
        (rows.length === 0 && !q && filter === "all" && !loading ? (
          <Empty>Контрагентів ще немає. Тут з’являться компанії, з якими у вас є договір-заявка або рейс.</Empty>
        ) : rows.length === 0 ? (
          <Empty>{loading ? "Завантаження…" : "Нікого не знайдено за цим фільтром."}</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="list min-w-[900px]">
              <thead>
                <tr>
                  <th>Назва</th><th>Код</th><th>Ролі щодо нас</th>
                  <th className="num">Замовлень</th><th className="num">Рейсів</th><th>Останній рейс</th>
                  <th>Рейтинг</th><th>Телефон</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((c) => (
                  <tr key={c.id}>
                    <td className="font-semibold">
                      <Link href={`/cabinet/counterparties/${c.id}`}>{c.title}</Link>
                    </td>
                    <td className="tabular-nums">{c.code}</td>
                    <td>{c.roles.map((r) => r.label).join(", ")}</td>
                    <td className="num">{c.orders_count}</td>
                    <td className="num">{c.trips_count}</td>
                    <td>{fmtDate(c.last_trip)}</td>
                    <td>{c.rating ? <RatingBadge rating={c.rating} /> : <span className="text-quiet">—</span>}</td>
                    <td className="whitespace-nowrap">
                      {c.phone ? <a href={`tel:${c.phone.replace(/[^\d+]/g, "")}`}>{c.phone}</a> : <span className="text-quiet">—</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <LoadMore shown={rows.length} total={list.count} hasMore={list.hasMore} loading={loading} onMore={list.more} />
          </div>
        ))}
    </>
  );
}
