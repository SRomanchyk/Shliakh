"use client";

import { useState } from "react";
import { fmtMinutes } from "@/components/IdleTime";
import { useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import type { QueueSlot, QueueVisit, TripQueue as TripQueueData, TripQueueSide } from "@/lib/types";
import { useAction } from "@/lib/useAction";

/** «10:00–11:00» (з датою, якщо треба). */
export function slotLabel(start: string | null, end: string | null, withDate = true): string {
  if (!start) return "—";
  const a = fmtDateTime(start);
  const b = end ? fmtDateTime(end).slice(-5) : "";
  return `${withDate ? a : a.slice(-5)}${b ? `–${b}` : ""}`;
}

/** Позначки машини в черзі: далеко від точки, запізнення, без запису, пропуски. */
export function QueueMarks({ v }: { v: Pick<QueueVisit, "far" | "distance_m" | "late" | "unbooked" | "skipped"> }) {
  const marks = [
    v.far && `далеко від точки${v.distance_m ? ` (${(v.distance_m / 1000).toFixed(1).replace(".", ",")} км)` : ""}`,
    v.late && "запізнилась понад допуск — слот згорів",
    v.unbooked && "без запису",
    v.skipped > 0 && `пропущено ${v.skipped} раз(и)`,
  ].filter(Boolean);
  if (!marks.length) return null;
  return <div className="text-[12px] text-amber-800">⚠ {marks.join(" · ")}</div>;
}

function SlotPicker({ slots, onPick, busy, current }: { slots: QueueSlot[]; onPick: (s: string) => void; busy: boolean; current?: string | null }) {
  const [value, setValue] = useState("");
  const free = slots.filter((s) => s.free > 0 && s.start !== current);
  if (!free.length) return <p className="text-[12px] text-quiet">Вільних слотів немає.</p>;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select className="field min-w-0 flex-1" value={value} onChange={(e) => setValue(e.target.value)} aria-label="Слот">
        <option value="">— оберіть слот —</option>
        {free.map((s) => (
          <option key={s.start} value={s.start}>
            {slotLabel(s.start, s.end)} · вільно {s.free} з {s.capacity}
          </option>
        ))}
      </select>
      <button className="btn-secondary" disabled={busy || !value} onClick={() => onPick(value)}>
        {current ? "Перенести" : "Забронювати"}
      </button>
    </div>
  );
}

function Side({ tripId, side, s, onDone }: { tripId: number; side: "loading" | "unloading"; s: TripQueueSide; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const v = s.visit;
  const book = (start: string) => run(`trips/${tripId}/queue/book`, { side, start });
  const title = side === "loading" ? "Завантаження" : "Вивантаження";
  if (!v && s.point.mode === "none" && !s.can_book) return null;
  return (
    <div className="border-t border-line pt-2 first:border-0 first:pt-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        <span className="font-semibold">{title}: {s.point.name}</span>
        <span className="text-[12px] text-quiet">{s.point.mode_display}{s.point.required && " · запис обов’язковий"}</span>
      </div>
      {v ? (
        <div className="mt-1 text-[13px]">
          <div>
            <span className="badge bg-teal-light text-teal-dark">{v.state_display}</span>
            {v.number ? <b className="ml-2">№ {v.number} у черзі</b> : null}
            {v.ahead != null && v.state === "waiting" && <span className="text-quiet"> · попереду {v.ahead}</span>}
            {v.wait_min != null && v.state === "waiting" && <span className="text-quiet"> · ≈ {fmtMinutes(v.wait_min)}</span>}
          </div>
          {v.slot_start && (
            <div>
              Слот: {slotLabel(v.slot_start, v.slot_end)}
              {!v.slot_confirmed && <span className="text-amber-800"> · запропоновано системою, чекає підтвердження</span>}
              {v.original_slot_start && <span className="text-quiet"> · первинний {fmtDateTime(v.original_slot_start)}</span>}
            </div>
          )}
          {v.arrived_at && <div>Прибула {fmtDateTime(v.arrived_at)}{v.on_site_min != null && ` · на точці ${fmtMinutes(v.on_site_min)}`}</div>}
          {v.idle_from && v.idle_from !== v.arrived_at && <div className="text-quiet">Простій рахується від {fmtDateTime(v.idle_from)} (правила черги)</div>}
          {v.called_at && <div>Викликано {fmtDateTime(v.called_at)}{v.call_note && `: ${v.call_note}`}</div>}
          {v.paused && <div className="text-amber-800">Приймання на точці зупинено: {v.pause_reason}</div>}
          <QueueMarks v={v} />
        </div>
      ) : (
        <p className="mt-1 text-[13px] text-quiet">{s.point.mode === "slots" ? "Слот не заброньовано." : "Машина ще не на точці."}</p>
      )}
      {s.can_book && (
        <div className="mt-2 flex flex-col gap-2">
          {s.can_book === "carrier" && v && v.slot_start && !v.slot_confirmed && (
            <button className="btn" disabled={busy} onClick={() => book(v.slot_start!)}>
              Підтвердити слот {slotLabel(v.slot_start, v.slot_end, false)}
            </button>
          )}
          {s.can_book === "carrier" && !v?.slot_start && s.suggestion && (
            <button className="btn" disabled={busy} onClick={() => book(s.suggestion!.start)}>
              Забронювати найближчий: {slotLabel(s.suggestion.start, s.suggestion.end)}
            </button>
          )}
          <SlotPicker slots={s.slots} busy={busy} onPick={book} current={v?.state === "booked" ? v.slot_start : null} />
          {s.can_book === "point" && <p className="text-[11px] text-quiet">Склад переносить слот; перевізник і замовник отримають сповіщення.</p>}
        </div>
      )}
      {error && <p role="alert" className="mt-1 text-[12px] text-red-700">{error}</p>}
    </div>
  );
}

/** Черга рейсу в картці (хвиля 2): слот, № у черзі, очікування, простій від слоту — без сум. */
export default function TripQueue({ tripId, onChanged }: { tripId: number; onChanged?: () => void }) {
  const { data, reload } = useApi<TripQueueData>(`trips/${tripId}/queue`);
  if (!data) return null;
  const sides = (["loading", "unloading"] as const).filter((k) => data.sides[k]);
  const shown = sides.filter((k) => {
    const s = data.sides[k]!;
    return s.visit || s.point.mode !== "none" || s.can_book;
  });
  if (!shown.length) return null;
  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Черга на точках</h2>
      <div className="flex flex-col gap-2">
        {shown.map((k) => (
          <Side key={k} tripId={tripId} side={k} s={data.sides[k]!} onDone={() => { reload(); onChanged?.(); }} />
        ))}
      </div>
    </section>
  );
}
