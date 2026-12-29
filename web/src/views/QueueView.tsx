"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import ExcelLink from "@/components/ExcelLink";
import { fmtMinutes } from "@/components/IdleTime";
import { QueueMarks, slotLabel } from "@/components/TripQueue";
import { Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDateTime, fmtNum } from "@/lib/format";
import type { QueueFlowInfo, QueuePointInfo, QueueRow, QueueScreen, QueueSide } from "@/lib/types";
import { useAction } from "@/lib/useAction";

type Tab = "coming" | "queue" | "serving";
const TABS: { key: Tab; label: string }[] = [
  { key: "coming", label: "Їдуть до мене" },
  { key: "queue", label: "У черзі" },
  { key: "serving", label: "На обслуговуванні · прийнято сьогодні" },
];
const REFRESH_MS = 30_000;

function Vehicle({ r }: { r: QueueRow }) {
  return (
    <div>
      <Link href={`/cabinet/trips/${r.trip_id}`} className="font-semibold">{r.tractor}</Link>
      {r.trailer && <span className="text-quiet"> + {r.trailer}</span>}
      <div className="text-[12px] text-quiet">{r.driver} · {r.carrier}</div>
      <div className="text-[12px] text-quiet">ТТН {r.ttn_number} · {r.cargo}</div>
    </div>
  );
}

/** Кнопки працівника точки біля машини в черзі: викликати («ваги 2»), «заїхала», пропустити. */
function QueueActions({ r, point, flow, onDone }: { r: QueueRow; point: QueuePointInfo; flow?: QueueFlowInfo; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const [note, setNote] = useState(r.call_note ?? "");
  if (!point.can_act || !r.visit_id) return null;
  const path = (a: string) => `queue/visits/${r.visit_id}/${a}`;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap gap-1">
        <input className="field w-36" placeholder="ваги 2, ворота Б" value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} aria-label="Куди заїжджати" />
        <button className="btn" disabled={busy || !!flow?.paused} onClick={() => run(path("call"), { note })}>
          {r.state === "called" ? "Викликати ще раз" : "Викликати"}
        </button>
        <button className="btn-secondary" disabled={busy} onClick={() => run(path("serve"))}>Заїхала</button>
        {r.state === "called" && (
          <button className="btn-secondary" disabled={busy || !r.can_skip} title="Через 15 хв після виклику: машина — у кінець черги" onClick={() => run(path("skip"))}>
            Пропустити
          </button>
        )}
      </div>
      {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
    </div>
  );
}

/** Зупинка й допуск запізнення — окремо для кожного потоку (два потоки черги). */
function PauseControls({ point, flow, onDone }: { point: QueuePointInfo; flow: QueueFlowInfo; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const [reason, setReason] = useState("");
  const [tolerance, setTolerance] = useState(String(flow.late_tolerance_min));
  if (!point.can_manage) return null;
  const base = `queue/points/${point.id}`;
  const what = flow.title.toLowerCase();
  return (
    <div className="flex flex-wrap items-end gap-2">
      {flow.paused ? (
        <button className="btn" disabled={busy} onClick={() => run(`${base}/resume`, { side: flow.side })}>Відновити {what}</button>
      ) : (
        <>
          <input className="field w-56" placeholder="Причина: ремонт ваг…" value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Причина зупинки" />
          <button className="btn-secondary" disabled={busy || !reason.trim()} onClick={() => run(`${base}/pause`, { reason, side: flow.side })}>Зупинити {what}</button>
        </>
      )}
      {flow.mode === "slots" && (
        <label className="flex items-center gap-1 text-[12px]">
          Допуск запізнення, хв
          <input className="field w-16" type="number" min={0} max={240} value={tolerance} onChange={(e) => setTolerance(e.target.value)} />
          <button className="btn-secondary" disabled={busy || tolerance === String(flow.late_tolerance_min)} onClick={() => run(`${base}/settings`, { late_tolerance_min: tolerance, side: flow.side })}>
            Зберегти
          </button>
        </label>
      )}
      {error && <p role="alert" className="w-full text-[12px] text-red-700">{error}</p>}
    </div>
  );
}

function Rows({ tab, rows, point, flow, onDone }: { tab: Tab; rows: QueueRow[]; point: QueuePointInfo; flow?: QueueFlowInfo; onDone: () => void }) {
  if (!rows.length) {
    return <Empty>{tab === "coming" ? "Машин, що їдуть до вас, немає." : tab === "queue" ? "Черга порожня." : "Поки нікого."}</Empty>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[13px]">
        <thead>
          <tr className="text-left text-[12px] text-quiet">
            {tab === "queue" && <th className="py-1 pr-2">№</th>}
            <th className="py-1 pr-2">Машина</th>
            <th className="py-1 pr-2">{tab === "coming" ? "Слот / прибуття" : "Слот"}</th>
            {tab !== "coming" && <th className="py-1 pr-2">Прибула</th>}
            {tab === "coming" && <th className="py-1 pr-2">Вага</th>}
            {tab === "queue" && <th className="py-1 pr-2">Чекає</th>}
            {tab === "serving" && <th className="py-1 pr-2">Заїхала / завершено</th>}
            <th className="py-1 pr-2">Стан</th>
            {tab === "queue" && <th className="py-1">Дії</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.trip_id}-${r.side}`} className="border-t border-line align-top">
              {tab === "queue" && <td className="py-1.5 pr-2 text-[16px] font-bold">{r.state === "called" ? "→" : r.number}</td>}
              <td className="py-1.5 pr-2"><Vehicle r={r} /></td>
              <td className="py-1.5 pr-2">
                {r.slot_start ? slotLabel(r.slot_start, r.slot_end) : <span className="text-quiet">без слоту</span>}
                {r.slot_confirmed === false && <div className="text-[12px] text-amber-800">ще не підтверджено перевізником</div>}
                {tab === "coming" && r.eta && <div className="text-[12px]">прибуття ≈ {fmtDateTime(r.eta)}</div>}
              </td>
              {tab !== "coming" && <td className="py-1.5 pr-2">{fmtDateTime(r.arrived_at)}</td>}
              {tab === "coming" && (
                <td className="py-1.5 pr-2">{r.loaded_t != null ? `${fmtNum(r.loaded_t, 3)} т` : `план ${fmtNum(r.planned_t, 3)} т`}</td>
              )}
              {tab === "queue" && (
                <td className="py-1.5 pr-2">
                  {fmtMinutes(r.on_site_min)}
                  {r.wait_min != null && r.state === "waiting" && <div className="text-[12px] text-quiet">ще ≈ {fmtMinutes(r.wait_min)}</div>}
                </td>
              )}
              {tab === "serving" && (
                <td className="py-1.5 pr-2">
                  {fmtDateTime(r.serving_at)}
                  {r.done_at && <div className="text-[12px] text-quiet">завершено {fmtDateTime(r.done_at)}</div>}
                </td>
              )}
              <td className="py-1.5 pr-2">
                {r.state_display}
                {r.call_note && r.state === "called" && <div className="text-[12px]">«{r.call_note}»</div>}
                {r.incident && <div className="text-[12px] text-red-700">інцидент</div>}
                <QueueMarks v={{ far: !!r.far, distance_m: r.distance_m ?? null, late: !!r.late, unbooked: !!r.unbooked, skipped: r.skipped ?? 0 }} />
                {r.unbooked && r.idle_from_call && <div className="text-[12px] text-amber-800">запис обов’язковий — простій від виклику</div>}
              </td>
              {tab === "queue" && <td className="py-1.5"><QueueActions r={r} point={point} flow={flow} onDone={onDone} /></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FlowSummary({ f }: { f: QueueFlowInfo }) {
  return (
    <span>
      {f.mode_display}{f.required && " · запис обов’язковий"} · {f.throughput_per_hour} машин/год · {f.hours}
    </span>
  );
}

function PointQueue({ id }: { id: number }) {
  const [day, setDay] = useState(() => new Date().toLocaleDateString("sv-SE"));
  const [tab, setTab] = useState<Tab>("queue");
  const [picked, setPicked] = useState<QueueSide | null>(null);
  const { data, error, loading, reload } = useApi<QueueScreen>(`queue/points/${id}?date=${day}`);
  useEffect(() => {
    const timer = setInterval(reload, REFRESH_MS); // черга змінюється сама: прибуття водіїв, таймери
    return () => clearInterval(timer);
  }, [reload]);
  if (!data) return <Loading error={error} loading={loading} />;
  const p = data.point;
  // два потоки черги: «Приймання» (машини на вивантаження) і «Відвантаження» (під завантаження) — окремо
  const side: QueueSide = picked && p.sides.includes(picked) ? picked : p.sides[0] ?? "unloading";
  const flow = p.flows[side];
  const rowsOf = (t: Tab) => data.tabs[t].filter((r) => r.side === side);
  return (
    <section className="sheet flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-[15px] font-semibold text-plum">{p.name}</h2>
          {p.is_owner && <div className="text-[12px] text-quiet">Ваш склад: видно всі машини на точці, хто б не був відправником чи одержувачем.</div>}
        </div>
        {flow && <PauseControls key={side} point={p} flow={flow} onDone={reload} />}
      </div>
      {p.sides.length > 1 && (
        <div role="tablist" aria-label="Потік черги" className="grid gap-2 sm:grid-cols-2">
          {p.sides.map((s) => {
            const f = p.flows[s]!;
            const n = data.tabs.queue.filter((r) => r.side === s).length;
            return (
              <button key={s} role="tab" aria-selected={s === side} onClick={() => setPicked(s)}
                className={`rounded border px-3 py-2 text-left ${s === side ? "border-plum bg-plum/5" : "border-edge bg-white"}`}>
                <div className="font-semibold">{f.title} <span className="font-normal text-quiet">— {f.hint}</span></div>
                <div className="text-[12px] text-quiet"><FlowSummary f={f} /> · у черзі {n}{f.paused && " · зупинено"}</div>
              </button>
            );
          })}
        </div>
      )}
      {flow && p.sides.length === 1 && (
        <div className="text-[12px] text-quiet">{flow.title} ({flow.hint}): <FlowSummary f={flow} /></div>
      )}
      {flow?.paused && (
        <div role="status" className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-amber-900">
          {flow.title} зупинено{flow.paused_at && ` з ${fmtDateTime(flow.paused_at)}`}: {flow.pause_reason}. Водії й перевізники це бачать.
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <div role="tablist" className="flex flex-wrap gap-1">
          {TABS.map((t) => (
            <button key={t.key} role="tab" aria-selected={tab === t.key} onClick={() => setTab(t.key)}
              className={`h-9 rounded px-3 text-[13px] ${tab === t.key ? "bg-plum text-white" : "border border-edge bg-white"}`}>
              {t.label} ({rowsOf(t.key).length})
            </button>
          ))}
        </div>
        <label className="ml-auto flex items-center gap-1 text-[12px]">
          День
          <input className="field w-36" type="date" value={day} onChange={(e) => setDay(e.target.value)} />
        </label>
        <ExcelLink report="queue" params={{ point: p.id, tab, date: day, side }} />
      </div>
      <Rows tab={tab} rows={rowsOf(tab)} point={p} flow={flow} onDone={reload} />
      {tab === "coming" && side === "unloading" && (
        <p className="text-[11px] text-quiet">На вивантаження показуємо лише завантажені машини: заплановані рейси склад бачить у прогнозі.</p>
      )}
    </section>
  );
}

/** Екран черги складу (хвиля 2, задача 2.4): відправник і одержувач, кожна точка окремо. */
export default function QueueView() {
  const { data, error, loading } = useApi<QueuePointInfo[]>("queue/points");
  const [picked, setPicked] = useState<number | null>(null);
  if (!data) return <div className="p-4"><Loading error={error} loading={loading} /></div>;
  const current = picked ?? data[0]?.id ?? null;
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-3 p-3 sm:p-4">
      <h1 className="text-[18px] font-semibold">Черга на моїх точках</h1>
      {!data.length ? (
        <Empty>Немає точок, де ваша компанія — вантажовідправник чи вантажоодержувач. Додайте точку в розділі «Точки».</Empty>
      ) : (
        <>
          {data.length > 1 && (
            <div className="flex flex-wrap gap-2">
              {data.map((p) => (
                <button key={p.id} onClick={() => setPicked(p.id)}
                  className={`rounded border px-3 py-1.5 text-left text-[13px] ${p.id === current ? "border-plum bg-plum/5" : "border-edge bg-white"}`}>
                  <div className="font-semibold">{p.name}</div>
                  <div className="text-[12px] text-quiet">
                    їдуть {p.coming ?? 0} · у черзі {p.in_queue ?? 0} · на обслуговуванні {p.serving ?? 0}{p.paused && " · зупинено"}
                  </div>
                </button>
              ))}
            </div>
          )}
          {current != null && <PointQueue key={current} id={current} />}
        </>
      )}
    </div>
  );
}
