"use client";

import { useState } from "react";
import { useApi } from "@/lib/api";
import { useAction } from "@/lib/useAction";
import type { Allocation, OrderDetail, QueueSlot, Tractor } from "@/lib/types";
import { slotLabel } from "./TripQueue";

/** Вільні слоти точки завантаження на дату (черга, хвиля 2). */
type PointSlots = { point: { id: number; name: string; mode: string; required: boolean }; slots: QueueSlot[] };

/** Р-2. Призначити зчіпку на рейс: дата й тягач; причіп і водій — з прив'язок на цю дату. */
export default function AssignTrip({ order, allocation, onDone }: { order: OrderDetail; allocation: Allocation; onDone: () => void }) {
  const today = new Date().toISOString().slice(0, 10);
  // період завантаження — за договором-заявкою (узгодження, хвиля 5), інакше — із замовлення
  const from = allocation.date_from ?? order.date_from;
  const to = allocation.date_to ?? order.date_to;
  const start = today > from && today <= to ? today : from;
  const [date, setDate] = useState(start);
  const [tractor, setTractor] = useState("");
  const tractors = useApi<Tractor[]>(date ? `tractors?on=${date}` : null);
  const [slot, setSlot] = useState("");
  const slots = useApi<PointSlots>(date ? `queue/points/${order.loading_point.id}/slots?date=${date}` : null);
  const slotMode = slots.data?.point.mode === "slots";
  const slotRequired = slotMode && slots.data!.point.required;
  const { run, busy, error } = useAction(() => {
    setTractor("");
    setSlot("");
    onDone();
  });

  const problem = (t: Tractor): string | null => {
    if (!t.is_active) return "не в роботі";
    if (!t.driver_today) return "немає водія на цю дату";
    if (!t.trailer_today) return "немає причепа на цю дату";
    if (t.trailer_today.body_code !== order.body) return `причіп — ${t.trailer_today.body.toLowerCase()}`;
    return null;
  };

  return (
    <form
      className="flex flex-wrap items-end gap-3 border-t border-line bg-teal-light/50 px-3 py-2"
      onSubmit={(e) => {
        e.preventDefault();
        run("trips/new", { allocation: allocation.id, tractor, date, slot: slot || undefined });
      }}
    >
      <label className="flex flex-col gap-0.5">
        <span className="label">Дата завантаження</span>
        <input className="field w-40" type="date" min={from} max={to} value={date} onChange={(e) => setDate(e.target.value)} />
      </label>
      <label className="flex min-w-0 flex-1 basis-full flex-col gap-0.5 sm:min-w-80 sm:basis-auto">
        <span className="label">Тягач (водій і причіп — з прив’язок на цю дату)</span>
        <select className="field" value={tractor} onChange={(e) => setTractor(e.target.value)}>
          <option value="">— оберіть —</option>
          {(tractors.data ?? []).map((t) => {
            const p = problem(t);
            return (
              <option key={t.id} value={t.id} disabled={Boolean(p)}>
                {t.plate} — {p ?? `${t.driver_today!.name}, причіп ${t.trailer_today!.plate}`}
              </option>
            );
          })}
        </select>
      </label>
      {/* Черга (хвиля 2): слот завантаження, якщо точка працює за записом на час */}
      {slotMode && (
        <label className="flex min-w-0 flex-col gap-0.5">
          <span className="label">Слот завантаження{slotRequired ? " (обов’язково)" : ""}</span>
          <select className="field" value={slot} onChange={(e) => setSlot(e.target.value)}>
            <option value="">{slotRequired ? "— оберіть —" : "без запису"}</option>
            {slots.data!.slots.map((s) => (
              <option key={s.start} value={s.start} disabled={s.free < 1}>
                {slotLabel(s.start, s.end, false)} · {s.free > 0 ? `вільно ${s.free}` : "зайнято"}
              </option>
            ))}
          </select>
        </label>
      )}
      <button className="btn" disabled={busy || !tractor || (slotRequired && !slot)}>Призначити рейс</button>
      {error && <p role="alert" className="w-full text-[12px] text-red-700">{error}</p>}
    </form>
  );
}
