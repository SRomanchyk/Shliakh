"use client";

import { useState } from "react";
import { fmtPeriod } from "@/lib/format";
import { useAction } from "@/lib/useAction";
import type { LoadingHours } from "@/lib/types";

type WindowOrder = LoadingHours & { id: number; status: string; date_from: string; date_to: string };

/** Вікно завантаження одним рядком: «12.01–15.01.2027, з 08:00 до 14:00» (хвиля 4). */
export function loadingWindow(o: { date_from: string; date_to: string } & Partial<LoadingHours>): string {
  return o.loading_window_display || fmtPeriod(o.date_from, o.date_to);
}

const hhmm = (v: string | null) => (v ? v.slice(0, 5) : "");

/** Зміна вікна завантаження замовником: дати й/або години з причиною. Перевізники з договорами, відправник
 *  і водії запланованих рейсів отримують сповіщення (водію — зі звуком, якщо змінилися години). */
export function LoadingWindowForm({ order, onDone, onCancel }: { order: WindowOrder; onDone: () => void; onCancel: () => void }) {
  const [f, setF] = useState({
    date_from: order.date_from, date_to: order.date_to,
    loading_time_from: hhmm(order.loading_time_from), loading_time_to: hhmm(order.loading_time_to), reason: "",
  });
  const action = useAction(onDone);
  const draft = order.status === "draft";
  const set = (k: keyof typeof f, v: string) => setF((s) => ({ ...s, [k]: v }));
  return (
    <form
      className="flex flex-col gap-2 border-b border-line bg-amber-50 px-4 py-3 text-[12px]"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await action.run(`orders/${order.id}/window`, f)) onCancel();
      }}
    >
      <p>
        Нове вікно завантаження.{" "}
        {draft ? "Замовлення ще чернетка — зміна без сповіщень."
          : "Перевізники з договорами, вантажовідправник і водії запланованих рейсів отримають сповіщення; рейси, вже заплановані на дати поза новим періодом, спершу перенесіть чи скасуйте."}
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1">Завантаження з
          <input className="field w-40" type="date" required value={f.date_from} onChange={(e) => set("date_from", e.target.value)} />
        </label>
        <label className="flex flex-col gap-1">по
          <input className="field w-40" type="date" required value={f.date_to} onChange={(e) => set("date_to", e.target.value)} />
        </label>
        <label className="flex flex-col gap-1">Години з
          <input className="field w-28" type="time" value={f.loading_time_from} onChange={(e) => set("loading_time_from", e.target.value)} />
        </label>
        <label className="flex flex-col gap-1">до
          <input className="field w-28" type="time" value={f.loading_time_to} onChange={(e) => set("loading_time_to", e.target.value)} />
        </label>
        {!draft && (
          <label className="flex min-w-64 flex-1 flex-col gap-1">Причина зміни (її побачать перевізники й водії)
            <input className="field" required minLength={5} maxLength={300} value={f.reason} onChange={(e) => set("reason", e.target.value)} />
          </label>
        )}
      </div>
      <p className="text-quiet">Години порожні — у години роботи точки.</p>
      {action.error && <p role="alert" className="text-red-800">{action.error}</p>}
      <div className="flex gap-2">
        <button className="btn" disabled={action.busy || (!draft && f.reason.trim().length < 5)}>Змінити вікно</button>
        <button type="button" className="btn-secondary" onClick={onCancel}>Не зараз</button>
      </div>
    </form>
  );
}

/** Лише години вікна: «з 08:00 до 14:00», «з 08:00», «до 14:00» або порожньо. */
export function loadingHours(o: Partial<LoadingHours>): string {
  return [o.loading_time_from && `з ${hhmm(o.loading_time_from)}`, o.loading_time_to && `до ${hhmm(o.loading_time_to)}`]
    .filter(Boolean).join(" ");
}
