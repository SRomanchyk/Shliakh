"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import TripsTable from "@/components/TripsTable";
import { Badge, ControlPanel, Empty, Field, Loading, ProgressBar } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDateTime, fmtNum, fmtPeriod, fmtUah } from "@/lib/format";
import type { OrderDetail, Trip } from "@/lib/types";

type Tab = "allocations" | "offers" | "trips";

/** З-3. Картка замовлення: що веземо, звідки й куди, хто везе, рейси й прогрес за вагою. */
export default function OrderView() {
  const { id } = useParams<{ id: string }>();
  const { data: o, error, loading } = useApi<OrderDetail>(`orders/${id}`);
  const trips = useApi<Trip[]>(`trips?order=${id}`);
  const [tab, setTab] = useState<Tab>("allocations");

  if (!o) {
    return (
      <>
        <ControlPanel crumbs={[{ label: "Замовлення", href: "/cabinet/orders" }]} title="…" />
        <Loading error={error} loading={loading} />
      </>
    );
  }

  const isCustomer = o.my_roles.includes("customer");
  const suffix = o.rate_unit === "per_t" ? "грн/т" : "грн/рейс";
  const tabs: { key: Tab; label: string; count: number; show: boolean }[] = [
    { key: "allocations", label: "Розподіл і договори", count: o.allocations.length, show: true },
    { key: "offers", label: "Пропозиції", count: o.offers.length, show: isCustomer || o.offers.length > 0 },
    { key: "trips", label: "Рейси (ТТН)", count: trips.data?.length ?? 0, show: true },
  ];

  return (
    <>
      <ControlPanel crumbs={[{ label: "Замовлення", href: "/cabinet/orders" }]} title={`№${o.number}`}>
        <Badge code={o.status}>{o.status_display}</Badge>
      </ControlPanel>

      <div className="flex flex-col gap-4 p-4">
        <section className="sheet">
          <div className="mb-3 flex flex-wrap items-baseline gap-x-6 gap-y-1">
            <h2 className="text-[17px] font-semibold">{o.cargo_name}</h2>
            <span className="text-quiet">{fmtNum(o.total_t, 3)} т · {o.planned_trips} рейсів по {fmtNum(o.trip_t, 3)} т</span>
          </div>

          <div className="grid gap-x-8 lg:grid-cols-2">
            <dl>
              <Field label="Замовник">{o.customer.title}</Field>
              <Field label="Вантажовідправник">{o.shipper.title}</Field>
              <Field label="Вантажоодержувач">{o.consignee.title}</Field>
              <Field label="Вид вантажу">{o.cargo_type}</Field>
              <Field label="Ціна вантажу">{o.cargo_price_per_t ? `${fmtUah(o.cargo_price_per_t)} за т` : ""}</Field>
              <Field label="Пакування">{o.packaging}</Field>
              <Field label="Супровідні документи">{o.accompanying_docs}</Field>
            </dl>
            <dl>
              <Field label="Завантаження">
                {o.loading_point.name}
                <div className="text-[12px] text-quiet">{o.loading_point.address} · {o.loading_point.hours}</div>
              </Field>
              <Field label="Вивантаження">
                {o.unloading_point.name}
                <div className="text-[12px] text-quiet">{o.unloading_point.address} · {o.unloading_point.hours}</div>
              </Field>
              <Field label="Відстань">{o.distance_km ? `${o.distance_km} км` : ""}</Field>
              <Field label="Період завантаження">{fmtPeriod(o.date_from, o.date_to)}</Field>
              <Field label="Кузов">{o.body_display}{o.temperature && `, ${o.temperature}`}</Field>
              <Field label="Ставка">{o.rate_unit_display}</Field>
              {isCustomer && <Field label="Бюджет">{o.budget_rate ? `${fmtNum(o.budget_rate)} ${suffix}` : "запит цін"}</Field>}
            </dl>
          </div>
          {o.notes && <p className="mt-3 border-t border-line pt-2 text-[12px] text-neutral-700">{o.notes}</p>}

          <div className="mt-4 border-t border-line pt-3">
            <div className="mb-1 flex flex-wrap justify-between gap-2 text-[12px]">
              <span className="font-semibold">Виконання за вагою на вивантаженні: {o.progress.percent}%</span>
              <span className="text-quiet">
                доставлено {fmtNum(o.progress.delivered_t, 3)} з {fmtNum(o.total_t, 3)} т · {o.progress.delivered_trips} з {o.planned_trips} рейсів ·
                в дорозі {o.progress.active_trips} · заплановано {o.progress.planned_trips}
              </span>
            </div>
            <ProgressBar percent={o.progress.percent} />
          </div>
        </section>

        <section className="sheet p-0">
          <div className="flex gap-1 border-b border-line px-3" role="tablist">
            {tabs.filter((t) => t.show).map((t) => (
              <button
                key={t.key}
                role="tab"
                aria-selected={tab === t.key}
                onClick={() => setTab(t.key)}
                className={`-mb-px border-b-2 px-3 py-2 text-[13px] ${tab === t.key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
              >
                {t.label} <span className="text-quiet">{t.count}</span>
              </button>
            ))}
          </div>

          {tab === "allocations" &&
            (o.allocations.length ? (
              <table className="list">
                <thead>
                  <tr>
                    <th>Перевізник</th>
                    <th className="num">Рейсів</th>
                    <th className="num">Обсяг, т</th>
                    <th className="num">Ставка</th>
                    <th className="num">Сума</th>
                    <th>Договір-заявка</th>
                    <th>Стан</th>
                  </tr>
                </thead>
                <tbody>
                  {o.allocations.map((a) => (
                    <tr key={a.id}>
                      <td>{a.carrier.title}</td>
                      <td className="num">{a.trips}</td>
                      <td className="num">{fmtNum(a.volume_t, 3)}</td>
                      <td className="num whitespace-nowrap">{a.rate == null ? <span className="text-quiet">прихована</span> : `${fmtNum(a.rate)} ${suffix}`}</td>
                      <td className="num whitespace-nowrap">{a.amount == null ? "—" : fmtUah(a.amount)}</td>
                      <td>{a.contract_number || "—"}</td>
                      <td>
                        <Badge code={a.contract_status}>{a.contract_status_display}</Badge>
                        {a.signed_at && <span className="ml-2 text-[12px] text-quiet">{fmtDateTime(a.signed_at)}</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>Обсяг ще не розподілено між перевізниками.</Empty>
            ))}

          {tab === "offers" &&
            (o.offers.length ? (
              <table className="list">
                <thead>
                  <tr>
                    <th>Перевізник</th>
                    <th className="num">Ставка</th>
                    <th className="num">Рейсів</th>
                    <th>Коментар</th>
                    <th>Подано</th>
                    <th>Стан</th>
                  </tr>
                </thead>
                <tbody>
                  {o.offers.map((f) => (
                    <tr key={f.id}>
                      <td>{f.carrier.title}</td>
                      <td className="num whitespace-nowrap">{fmtNum(f.rate)} {suffix}</td>
                      <td className="num">{f.trips}</td>
                      <td>{f.comment}</td>
                      <td className="whitespace-nowrap">{fmtDateTime(f.created_at)}</td>
                      <td><Badge code={f.status}>{f.status_display}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>Пропозицій ще немає.</Empty>
            ))}

          {tab === "trips" && (trips.data ? <TripsTable trips={trips.data} showOrder={false} /> : <Loading error={trips.error} loading />)}
        </section>
      </div>
    </>
  );
}
