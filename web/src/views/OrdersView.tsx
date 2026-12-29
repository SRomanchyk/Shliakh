"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import ExcelLink from "@/components/ExcelLink";
import { Badge, ControlPanel, DateRange, Empty, LoadMore, Loading, ProgressBar } from "@/components/ui";
import { type Page, useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtNum, fmtPeriod } from "@/lib/format";
import { CanDo, useSession } from "@/lib/session";
import type { Order, Role } from "@/lib/types";

const FILTERS = {
  active: { label: "Активні", statuses: ["published", "contracting", "in_progress"] },
  draft: { label: "Чернетки", statuses: ["draft"] },
  done: { label: "Завершені", statuses: ["completed", "cancelled"] },
  all: { label: "Усі", statuses: null },
} as const;
type FilterKey = keyof typeof FILTERS;

const ROLE_LABEL: Record<Role, string> = {
  customer: "замовник",
  carrier: "перевізник",
  shipper: "відправник",
  consignee: "одержувач",
};

/** З-1 (замовник), Р-2 (перевізник); відправник і одержувач бачать замовлення, де вони вказані. */
export default function OrdersView() {
  const router = useRouter();
  const { company } = useSession();
  const [filter, setFilter] = useState<FilterKey>("active");
  const [query, setQuery] = useState("");
  const [range, setRange] = useState({ from: "", to: "" });
  const q = useDebounced(query.trim());
  // Пошук, вкладки й сторінки — на сервері: у сезон у замовника сотні замовлень.
  const list = usePagedList<Order, Page<Order, { status_counts: Record<string, number> }>>(
    withParams("orders", {
      status: (FILTERS[filter].statuses as readonly string[] | null)?.join(","),
      q,
      date_from: range.from,
      date_to: range.to,
    }),
  );
  const { error, loading } = list;
  const data = list.data;
  const orders = list.rows;
  const count = (k: FilterKey) => {
    const s = FILTERS[k].statuses as readonly string[] | null;
    const counts = data?.status_counts;
    return counts ? Object.entries(counts).reduce((sum, [code, n]) => (!s || s.includes(code) ? sum + n : sum), 0) : "";
  };
  const showRole = new Set(orders.flatMap((o) => o.my_roles)).size > 1;

  return (
    <>
      <ControlPanel title={company.is_carrier && !company.is_customer ? "Мої замовлення" : "Замовлення"}>
        <input
          type="search"
          placeholder="Пошук: номер, вантаж, точка, компанія…"
          aria-label="Пошук замовлень"
          className="field w-full sm:w-64"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <DateRange label="Період" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
        <ExcelLink
          report="orders"
          params={{ status: (FILTERS[filter].statuses as readonly string[] | null)?.join(","), q, date_from: range.from, date_to: range.to }}
        />
        {company.is_customer && (
          <CanDo action="orders">
            <Link href="/cabinet/orders/new" className="btn hover:text-white">Нове замовлення</Link>
          </CanDo>
        )}
      </ControlPanel>

      <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="group" aria-label="Фільтр замовлень">
        {(Object.keys(FILTERS) as FilterKey[]).map((k) => (
          <button
            key={k}
            aria-pressed={filter === k}
            onClick={() => setFilter(k)}
            className={`-mb-px shrink-0 border-b-2 px-3 whitespace-nowrap pointer-coarse:py-2.5 py-1.5 text-[13px] ${filter === k ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {FILTERS[k].label} <span className="text-quiet">{count(k)}</span>
          </button>
        ))}
      </div>

      <Loading error={error} loading={loading && !data} />
      {data && orders.length > 0 && (
        // Телефон і планшет — картки замовлень
        <ul className="grid gap-2 p-2 sm:grid-cols-2 sm:p-3 lg:hidden">
          {orders.map((o) => (
            <li key={o.id} className="flex flex-col gap-1 rounded border border-line bg-white p-3">
              <div className="flex items-center gap-2">
                <Link href={`/cabinet/orders/${o.id}`} className="-my-2 py-2 text-[15px] font-semibold">№{o.number}</Link>
                <span className="min-w-0 truncate">{o.cargo_name}</span>
                <span className="ml-auto shrink-0"><Badge code={o.status}>{o.status_display}</Badge></span>
              </div>
              <div>{o.loading_point.name} → {o.unloading_point.name}</div>
              <div className="text-[12px] text-quiet">
                {fmtPeriod(o.date_from, o.date_to)} · {fmtNum(o.total_t, 3)} т · {o.body_display}{o.temperature && `, ${o.temperature}`}
                {o.distance_km && ` · ${o.distance_km} км`}
              </div>
              <ProgressBar percent={o.progress.percent} />
              <div className="text-[12px] text-quiet">
                {fmtNum(o.progress.delivered_t, 3)} з {fmtNum(o.total_t, 3)} т · {o.progress.delivered_trips} з {o.planned_trips} рейсів
              </div>
              <div className="text-[12px]">
                {o.carriers.length ? o.carriers.join(", ") : <span className="text-quiet">перевізників ще немає</span>}
                {showRole && <span className="text-quiet"> · ваша роль: {o.my_roles.map((r) => ROLE_LABEL[r]).join(", ").toLowerCase()}</span>}
              </div>
            </li>
          ))}
        </ul>
      )}
      {data && (
        <div className="overflow-x-auto">
          <table className="list hidden min-w-[1000px] lg:table">
            <thead>
              <tr>
                <th>№</th>
                <th>Вантаж</th>
                <th>Маршрут</th>
                <th>Період</th>
                <th className="num">Обсяг</th>
                <th>Виконання за вагою</th>
                <th>Перевізники</th>
                {showRole && <th>Ваша роль</th>}
                <th>Статус</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((o) => (
                <tr key={o.id} className="cursor-pointer" onClick={() => router.push(`/cabinet/orders/${o.id}`)}>
                  <td className="font-semibold">
                    <Link href={`/cabinet/orders/${o.id}`} onClick={(e) => e.stopPropagation()}>{o.number}</Link>
                  </td>
                  <td>
                    {o.cargo_name}
                    <div className="text-[12px] text-quiet">{o.body_display}{o.temperature && `, ${o.temperature}`}</div>
                  </td>
                  <td>
                    {o.loading_point.name} → {o.unloading_point.name}
                    {o.distance_km && <div className="text-[12px] text-quiet">{o.distance_km} км</div>}
                  </td>
                  <td className="whitespace-nowrap">{fmtPeriod(o.date_from, o.date_to)}</td>
                  <td className="num whitespace-nowrap">{fmtNum(o.total_t, 3)} т</td>
                  <td className="w-56">
                    <ProgressBar percent={o.progress.percent} />
                    <div className="mt-0.5 text-[12px] text-quiet">
                      {fmtNum(o.progress.delivered_t, 3)} з {fmtNum(o.total_t, 3)} т · {o.progress.delivered_trips} з {o.planned_trips} рейсів
                    </div>
                  </td>
                  <td>{o.carriers.length ? o.carriers.join(", ") : <span className="text-quiet">ще немає</span>}</td>
                  {showRole && <td>{o.my_roles.map((r) => ROLE_LABEL[r]).join(", ")}</td>}
                  <td><Badge code={o.status}>{o.status_display}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
          {orders.length === 0 && <Empty>{loading ? "Завантаження…" : "Немає замовлень за цим фільтром."}</Empty>}
          <LoadMore shown={orders.length} total={list.count} hasMore={list.hasMore} loading={loading} onMore={list.more} />
        </div>
      )}
    </>
  );
}
