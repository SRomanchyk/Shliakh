"use client";

import { Fragment, useState } from "react";
import { idleTerms } from "@/components/IdleTime";
import { Badge, ControlPanel, DateRange, Empty, LoadMore, Loading } from "@/components/ui";
import { useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtNum, fmtPeriod, fmtUah } from "@/lib/format";
import { CanDo } from "@/lib/session";
import { useAction } from "@/lib/useAction";
import type { Offer, Order } from "@/lib/types";

type MarketOrder = Order & { free_trips: number; my_offers: Offer[] };

function OfferForm({ order, onDone }: { order: MarketOrder; onDone: () => void }) {
  const [rate, setRate] = useState(order.budget_rate ? String(order.budget_rate) : "");
  const [trips, setTrips] = useState(String(order.free_trips));
  const [comment, setComment] = useState("");
  const { run, busy, error } = useAction(onDone);
  const unit = order.rate_unit === "per_t" ? "грн/т" : "грн/рейс";
  const amount = Number(rate) * Number(trips) * (order.rate_unit === "per_t" ? order.trip_t : 1);

  return (
    <form
      className="flex flex-wrap items-end gap-3 bg-teal-light/50 px-3 py-2"
      onSubmit={(e) => {
        e.preventDefault();
        run(`market/${order.id}/offer`, { rate, trips, comment });
      }}
    >
      <label className="flex flex-col gap-0.5">
        <span className="label">Ставка, {unit}</span>
        <input className="field w-28 text-right" inputMode="decimal" required value={rate} onChange={(e) => setRate(e.target.value)} />
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Рейсів (з {order.free_trips})</span>
        <input className="field w-20 text-right" inputMode="numeric" required value={trips} onChange={(e) => setTrips(e.target.value)} />
      </label>
      <label className="flex min-w-0 flex-1 basis-full flex-col gap-0.5 sm:min-w-60 sm:basis-auto">
        <span className="label">Коментар для замовника</span>
        <input className="field" placeholder="Напр. можемо почати 28.12" value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      <span className="pb-1 text-[12px] text-quiet">{amount > 0 && `разом ≈ ${fmtUah(amount)}`}</span>
      <button className="btn" disabled={busy}>Подати пропозицію</button>
      <p className="w-full text-[12px] text-quiet">
        Простій (умова замовлення, ви погоджуєтесь на неї пропозицією): {idleTerms(order.free_hours, order.idle_rate)}.
      </p>
      {error && <p role="alert" className="w-full text-[12px] text-red-700">{error}</p>}
    </form>
  );
}

/** Р-1. Доступні замовлення: опубліковані, з вільними рейсами, під мій тип кузова. */
export default function MarketView() {
  const [query, setQuery] = useState("");
  const [range, setRange] = useState({ from: "", to: "" });
  const q = useDebounced(query.trim());
  const list = usePagedList<MarketOrder>(withParams("market", { q, date_from: range.from, date_to: range.to }));
  const { error, loading, reload } = list;
  const data = list.data ? list.rows : null;
  const filtered = !!(q || range.from || range.to);
  const [open, setOpen] = useState<number | null>(null);
  const withdraw = useAction(reload);

  return (
    <>
      <ControlPanel title="Доступні замовлення">
        <span className="text-[12px] text-quiet">лише замовлення під кузови вашого автопарку</span>
        <input
          type="search"
          placeholder="Пошук: номер, вантаж, точка, замовник…"
          aria-label="Пошук замовлень"
          className="field w-full sm:w-64"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <DateRange label="Період" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
      </ControlPanel>
      {withdraw.error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-800">{withdraw.error}</p>}
      <Loading error={error} loading={loading && !data} />
      {data &&
        (data.length === 0 ? (
          <Empty>{filtered ? "Нічого не знайдено за цим пошуком." : "Зараз немає відкритих замовлень під ваш автопарк."}</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="list min-w-[1050px]">
              <thead>
                <tr>
                  <th>№</th><th>Вантаж</th><th>Маршрут</th><th>Період</th><th className="num">Вільно рейсів</th>
                  <th className="num">Бюджет</th><th>Замовник</th><th>Моя пропозиція</th><th></th>
                </tr>
              </thead>
              <tbody>
                {data.map((o) => {
                  const pending = o.my_offers.find((f) => f.status === "pending");
                  const unit = o.rate_unit === "per_t" ? "грн/т" : "грн/рейс";
                  return (
                    <Fragment key={o.id}>
                      <tr>
                        <td className="font-semibold">{o.number}</td>
                        <td>
                          {o.cargo_name}
                          <div className="text-[12px] text-quiet">{o.body_display}{o.temperature && `, ${o.temperature}`} · рейс {fmtNum(o.trip_t, 3)} т</div>
                        </td>
                        <td>
                          {o.loading_point.name} → {o.unloading_point.name}
                          {o.distance_km && <div className="text-[12px] text-quiet">{o.distance_km} км</div>}
                        </td>
                        <td className="whitespace-nowrap">{fmtPeriod(o.date_from, o.date_to)}</td>
                        <td className="num">{o.free_trips} з {o.planned_trips}</td>
                        <td className="num whitespace-nowrap">{o.budget_rate ? `${fmtNum(o.budget_rate)} ${unit}` : <span className="text-quiet">запит цін</span>}</td>
                        <td>{o.customer.title}</td>
                        <td>
                          {o.my_offers.length === 0 && <span className="text-quiet">—</span>}
                          {o.my_offers.map((f) => (
                            <div key={f.id} className="whitespace-nowrap">
                              {fmtNum(f.rate)} {unit} × {f.trips} <Badge code={f.status}>{f.status_display}</Badge>
                            </div>
                          ))}
                        </td>
                        <td className="text-right whitespace-nowrap">
                          {pending ? (
                            <CanDo action="offers">
                              <button className="btn-secondary" disabled={withdraw.busy} onClick={() => withdraw.run(`offers/${pending.id}/withdraw`)}>
                                Відкликати
                              </button>
                            </CanDo>
                          ) : (
                            <CanDo trade action="offers">
                              <button className="btn" onClick={() => setOpen(open === o.id ? null : o.id)}>
                                {open === o.id ? "Сховати" : "Запропонувати"}
                              </button>
                            </CanDo>
                          )}
                        </td>
                      </tr>
                      {open === o.id && !pending && (
                        <tr>
                          <td colSpan={9} className="p-0">
                            <OfferForm order={o} onDone={() => { setOpen(null); reload(); }} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
            <LoadMore shown={data.length} total={list.count} hasMore={list.hasMore} loading={loading} onMore={list.more} />
          </div>
        ))}
    </>
  );
}
