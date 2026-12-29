"use client";

import { useEffect, useRef } from "react";
import { fmtDateTime } from "@/lib/format";
import type { QueueVisit } from "@/lib/types";

/** Черга для водія (хвиля 2): слот, номер у черзі, очікування, виклик «заїжджайте» — великим банером і звуком.
 *  Дані — зі сторінки водія (api/driver_views.py → queue), тож працює й без push-сповіщень. */
export type DriverQueue = Partial<QueueVisit> & {
  side: string;
  state: QueueVisit["state"] | null;
  point: QueueVisit["point"];
  paused: boolean;
  pause_reason: string;
};

const POLL_MS = 30_000;

const slot = (q: DriverQueue) =>
  q.slot_start && q.slot_end ? `${fmtDateTime(q.slot_start)}–${fmtDateTime(q.slot_end).slice(-5)}` : null;

/** Короткий сигнал і вібрація, коли водія викликали (сторінка має бути відкрита). */
function beep() {
  try {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (Ctx) {
      const ctx = new Ctx();
      [0, 0.35, 0.7].forEach((t) => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.frequency.value = 880;
        g.gain.value = 0.3;
        o.connect(g).connect(ctx.destination);
        o.start(ctx.currentTime + t);
        o.stop(ctx.currentTime + t + 0.25);
      });
    }
    navigator.vibrate?.([300, 150, 300, 150, 300]);
  } catch {
    /* звук — лише підказка; банер видно й без нього */
  }
}

/** Поки машина в черзі — оновлювати сторінку кожні 30 с, щоб виклик з'явився сам. */
export function useQueuePolling(q: DriverQueue | null | undefined, reload: () => void) {
  const active = q?.state === "waiting" || q?.state === "called" || q?.state === "booked";
  useEffect(() => {
    if (!active) return;
    const id = setInterval(reload, POLL_MS);
    return () => clearInterval(id);
  }, [active, reload]);
}

/** Координати телефона для «Я на місці»: перевірка, що водій біля точки (далі 2 км — позначка для складу). */
export function arrivalCoords(): Promise<Record<string, number>> {
  return new Promise((resolve) => {
    if (typeof navigator === "undefined" || !("geolocation" in navigator)) return resolve({});
    navigator.geolocation.getCurrentPosition(
      (pos) => resolve({ lat: Number(pos.coords.latitude.toFixed(6)), lng: Number(pos.coords.longitude.toFixed(6)) }),
      () => resolve({}),
      { enableHighAccuracy: true, maximumAge: 120_000, timeout: 5_000 },
    );
  });
}

export default function DriverQueueCard({ q, busy, onEnter }: { q?: DriverQueue | null; busy: boolean; onEnter: () => void }) {
  const prev = useRef<string | null | undefined>(q?.state);
  useEffect(() => {
    if (q?.state === "called" && prev.current !== "called") beep();
    prev.current = q?.state;
  }, [q?.state, q?.called_at]);

  if (!q || (q.point.mode === "none" && !q.state)) return null;
  const s = slot(q);

  if (q.state === "called") {
    return (
      <section role="alert" className="rounded-lg border-2 border-emerald-600 bg-emerald-50 p-4 text-center">
        <div className="text-[22px] font-bold text-emerald-900">Заїжджайте!</div>
        {q.call_note && <div className="mt-1 text-[20px] font-semibold">{q.call_note}</div>}
        <div className="mt-1 text-[13px] text-emerald-900">Викликано о {fmtDateTime(q.called_at!).slice(-5)} · {q.point.name}</div>
        <button className="mt-3 h-12 w-full rounded-lg bg-emerald-700 text-[17px] font-semibold text-white disabled:opacity-50" disabled={busy} onClick={onEnter}>
          Заїжджаю
        </button>
        <div className="mt-1 text-[12px] text-quiet">Не заїхали за 15 хв — склад може пропустити вас у кінець черги.</div>
      </section>
    );
  }

  return (
    <section className="rounded-lg border border-line bg-white p-3">
      <div className="text-[12px] font-semibold text-plum uppercase">Черга · {q.point.mode_display?.toLowerCase()}</div>
      {q.paused && (
        <div className="mt-1 rounded border border-amber-300 bg-amber-50 p-2 text-[14px] font-semibold text-amber-900">
          Приймання зупинено: {q.pause_reason}
        </div>
      )}
      {q.state === "waiting" && (
        <div className="mt-1">
          <div className="text-[20px] font-bold">Ви в черзі № {q.number}</div>
          <div className="text-[14px]">
            Перед вами {q.ahead} {q.ahead === 1 ? "машина" : "машин"}
            {q.wait_min != null && q.wait_min > 0 && <>, орієнтовно <b>{q.wait_min} хв</b></>}
          </div>
          {q.far && <div className="mt-1 text-[13px] text-amber-800">Ви відмітились далеко від точки — склад це бачить.</div>}
          {q.late && <div className="mt-1 text-[13px] text-amber-800">Запізнення понад допуск: слот згорів, ви в живій черзі.</div>}
        </div>
      )}
      {q.state === "serving" && <div className="mt-1 text-[17px] font-semibold">На обслуговуванні</div>}
      {q.state === "no_show" && (
        <div className="mt-1 text-[14px] font-semibold text-red-700">Слот згорів (не відмітились вчасно). Зверніться до диспетчера.</div>
      )}
      {s && q.state !== "serving" && (
        <div className="mt-1 text-[14px]">
          Слот: <b>{s}</b>
          {q.slot_confirmed === false && <span className="text-quiet"> · диспетчер ще не підтвердив</span>}
        </div>
      )}
      {!q.state && q.point.required && <div className="mt-1 text-[14px] text-red-700">Потрібен запис у чергу — зверніться до диспетчера.</div>}
      {q.state === "booked" && <div className="text-[12px] text-quiet">На місці натисніть «Я на місці» — станете в чергу.</div>}
    </section>
  );
}
