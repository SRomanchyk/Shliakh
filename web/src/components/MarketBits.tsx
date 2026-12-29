"use client";

import { useState } from "react";
import { idleTerms } from "@/components/IdleTime";
import { Badge } from "@/components/ui";
import { fmtNum, fmtUah } from "@/lib/format";
import { CanDo } from "@/lib/session";
import { useAction } from "@/lib/useAction";
import type { CustomerRating, Offer, Order } from "@/lib/types";

/** Відкрите замовлення на ринку: рядок списку або деталі з карти. */
export type MarketOrder = Order & {
  free_trips: number;
  my_offers: Offer[];
  /** Рейтинг замовника за відгуками перевізників; null — не видно (перевізник не акредитований). */
  customer_rating?: CustomerRating | null;
};

export const unitOf = (o: Pick<Order, "rate_unit">) => (o.rate_unit === "per_t" ? "грн/т" : "грн/рейс");

/** Подати пропозицію: ставка, кількість рейсів, коментар (наступний крок — рішення замовника). */
export function OfferForm({ order, onDone }: { order: MarketOrder; onDone: () => void }) {
  const [rate, setRate] = useState(order.budget_rate ? String(order.budget_rate) : "");
  const [trips, setTrips] = useState(String(order.free_trips));
  const [comment, setComment] = useState("");
  const { run, busy, error } = useAction(onDone);
  const unit = unitOf(order);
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
        Простій (умова замовлення, ви погоджуєтесь на неї пропозицією): {idleTerms(order)}.
      </p>
      {error && <p role="alert" className="w-full text-[12px] text-red-700">{error}</p>}
    </form>
  );
}

export function Budget({ o }: { o: MarketOrder }) {
  return o.budget_rate ? <>{fmtNum(o.budget_rate)} {unitOf(o)}</> : <span className="text-quiet">запит цін</span>;
}

export function MyOffers({ o }: { o: MarketOrder }) {
  if (o.my_offers.length === 0) return <span className="text-quiet">—</span>;
  return (
    <>
      {o.my_offers.map((f) => (
        <div key={f.id} className="whitespace-nowrap">
          {f.rate != null ? `${fmtNum(f.rate)} ${unitOf(o)} × ` : ""}{f.trips} рейс(ів) <Badge code={f.status}>{f.status_display}</Badge>
        </div>
      ))}
    </>
  );
}

export type OfferButtonProps = {
  o: MarketOrder;
  isOpen: boolean;
  onToggle: () => void;
  onWithdraw: (offerId: number) => void;
  busy: boolean;
};

/** Кнопка: відкликати свою пропозицію, що чекає, або відкрити форму нової. */
export function OfferButton({ o, isOpen, onToggle, onWithdraw, busy }: OfferButtonProps) {
  const pending = o.my_offers.find((f) => f.status === "pending");
  return pending ? (
    <CanDo action="offers">
      <button className="btn-secondary" disabled={busy} onClick={() => onWithdraw(pending.id)}>
        Відкликати
      </button>
    </CanDo>
  ) : (
    <CanDo trade action="offers">
      <button className="btn" onClick={onToggle}>{isOpen ? "Сховати" : "Запропонувати"}</button>
    </CanDo>
  );
}

/** Сума на мітці карти, коротко: «1 750 ₴/т», «48 тис ₴/рейс». */
export function pinPrice(price: number, unit: "per_t" | "per_trip"): string {
  if (unit === "per_t") return `${fmtNum(price, 0)} ₴/т`;
  if (price >= 1000) return `${fmtNum(price / 1000, price % 1000 ? 1 : 0)} тис ₴/рейс`;
  return `${fmtNum(price, 0)} ₴/рейс`;
}

/** Маршрут у Google Maps посиланням (без вбудованої карти Google, рішення 28.12.2026). */
export function routeUrl(from: { lat: number; lng: number }, to: { lat: number; lng: number }) {
  return `https://www.google.com/maps/dir/?api=1&origin=${from.lat},${from.lng}&destination=${to.lat},${to.lng}&travelmode=driving`;
}
