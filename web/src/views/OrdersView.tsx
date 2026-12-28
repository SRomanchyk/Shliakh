"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Badge, ControlPanel, Empty, Loading, ProgressBar } from "@/components/ui";
import { useApi } from "@/lib/api";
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
  const { data, error, loading } = useApi<Order[]>("orders");
  const [filter, setFilter] = useState<FilterKey>("active");
  const [query, setQuery] = useState("");

  const orders = (data ?? []).filter((o) => {
    const statuses = FILTERS[filter].statuses as readonly string[] | null;
    if (statuses && !statuses.includes(o.status)) return false;
    const q = query.trim().toLowerCase();
    return !q || `${o.number} ${o.cargo_name} ${o.loading_point.name} ${o.unloading_point.name}`.toLowerCase().includes(q);
  });
  const count = (k: FilterKey) => {
    const s = FILTERS[k].statuses as readonly string[] | null;
    return (data ?? []).filter((o) => !s || s.includes(o.status)).length;
  };
  const showRole = new Set((data ?? []).flatMap((o) => o.my_roles)).size > 1;

  return (
    <>
      <ControlPanel title={company.is_carrier && !company.is_customer ? "Мої замовлення" : "Замовлення"}>
        <input
          type="search"
          placeholder="Пошук: номер, вантаж, точка…"
          aria-label="Пошук замовлень"
          className="field w-64"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {company.is_customer && (
          <CanDo>
            <Link href="/cabinet/orders/new" className="btn hover:text-white">Нове замовлення</Link>
          </CanDo>
        )}
      </ControlPanel>

      <div className="flex gap-1 border-b border-line bg-white px-4" role="group" aria-label="Фільтр замовлень">
        {(Object.keys(FILTERS) as FilterKey[]).map((k) => (
          <button
            key={k}
            aria-pressed={filter === k}
            onClick={() => setFilter(k)}
            className={`-mb-px border-b-2 px-3 py-1.5 text-[13px] ${filter === k ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {FILTERS[k].label} <span className="text-quiet">{count(k)}</span>
          </button>
        ))}
      </div>

      <Loading error={error} loading={loading && !data} />
      {data && (
        <div className="overflow-x-auto">
          <table className="list min-w-[1000px]">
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
          {orders.length === 0 && <Empty>Немає замовлень за цим фільтром.</Empty>}
        </div>
      )}
    </>
  );
}
