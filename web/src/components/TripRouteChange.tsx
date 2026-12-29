"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useApi } from "@/lib/api";
import { fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import type { CompanyBrief, PointBrief, ProposeState, RouteMode, RouteProposal, RouteState, TripChange } from "@/lib/types";

/**
 * Переадресація й переїзд рейсу (docs/exception-processes.md, розділ 2; задача 2.6).
 * Форма замовника і подробиці запиту в блоці «Запити на зміну».
 */

const n = (v: number | string | null | undefined) => (v == null || v === "" ? null : Number(v));

type Parties = {
  consignees: (CompanyBrief & { points: PointBrief[] })[];
  loading_points: PointBrief[];
  unloading_points: PointBrief[];
  limited: string | null;
};

type Mode = RouteMode;

const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "redirect", label: "Інший одержувач (переадресація)", hint: "Напр. партію перепродано млину — інша компанія й інша точка вивантаження." },
  { value: "relocate_unloading", label: "Інша точка того самого одержувача (переїзд)", hint: "Напр. термінал А переповнений — той самий порт, термінал Б." },
  { value: "relocate_loading", label: "Інша точка завантаження (переїзд)", hint: "Лише до виїзду машини: напр. на току скінчилося зерно, відправник просить на інший склад." },
];

export function surchargeLine(c: TripChange): string {
  if (!c.has_surcharge) return "без доплати";
  if (c.surcharge_rate == null) return "є доплата (суму бачать керівник, логіст і бухгалтер)";
  const unit = c.surcharge_unit === "per_t" ? "грн/т" : "грн за рейс";
  const total = n(c.surcharge_amount);
  return `${fmtNum(n(c.surcharge_rate))} ${unit}${c.surcharge_unit === "per_t" && total != null ? ` = ${fmtUah(total)}` : ""} з ПДВ`;
}

/** Точки для обраного виду зміни: для переадресації — спершу точки обраного одержувача, далі весь довідник. */
function usePointOptions(parties: Parties | null | undefined, mode: Mode, consignee: string, loadingId: number, unloadingId: number) {
  return useMemo<PointBrief[]>(() => {
    if (!parties) return [];
    if (mode === "relocate_loading") return parties.loading_points.filter((p) => p.id !== loadingId);
    if (mode === "redirect") {
      // спершу точки обраного одержувача, далі — увесь довідник (точка одна для всіх)
      const own = parties.consignees.find((c) => String(c.id) === consignee)?.points ?? [];
      const ids = new Set(own.map((p) => p.id));
      return [...own, ...parties.unloading_points.filter((p) => !ids.has(p.id))].filter((p) => p.id !== unloadingId);
    }
    return parties.unloading_points.filter((p) => p.id !== unloadingId);
  }, [parties, mode, consignee, loadingId, unloadingId]);
}

/** переадресація: доплата — дані з пропозиції складу, якими заповнюється форма замовника */
export type RouteInitial = { mode: Mode; consignee: string; point: string; reason: string; proposal: number };

export function initialFromProposal(p: RouteProposal): RouteInitial {
  return {
    mode: p.mode, consignee: p.consignee ? String(p.consignee.id) : "", point: String(p.point.id),
    reason: `${p.reason} (пропозиція: ${p.side_display.toLowerCase()} ${p.company})`, proposal: p.id,
  };
}

/** Форма замовника: що змінюється, нова точка (й одержувач), доплата, причина. */
export function RouteForm({ route, busy, onSubmit, onCancel, initial }: {
  route: RouteState;
  busy: boolean;
  onSubmit: (body: Record<string, unknown>) => void;
  onCancel: () => void;
  /** Заповнити з пропозиції складу (переадресація: доплата) */
  initial?: RouteInitial | null;
}) {
  const { data: parties, error } = useApi<Parties>("catalog/parties");
  const [mode, setMode] = useState<Mode>(initial?.mode ?? "redirect");
  const [consignee, setConsignee] = useState(initial?.consignee ?? "");
  const [point, setPoint] = useState(initial?.point ?? "");
  const [unit, setUnit] = useState<string>(route.rate_unit === "per_t" ? "per_t" : "per_trip");
  const [rate, setRate] = useState("");
  const [extraKm, setExtraKm] = useState("");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState(initial?.reason ?? "");

  const points = usePointOptions(parties, mode, consignee, route.loading_point.id, route.unloading_point.id);

  const total = n(rate) && unit === "per_t" ? n(rate)! * Number(route.tonnes) : n(rate);
  const submit = () => onSubmit({
    kind: mode === "redirect" ? "redirect" : "relocate",
    stage: mode === "relocate_loading" ? "loading" : "unloading",
    point: Number(point), consignee: mode === "redirect" ? Number(consignee) : undefined,
    surcharge_unit: rate ? unit : "", surcharge_rate: rate || null, extra_km: extraKm || null,
    point_note: note, reason, proposal: initial?.proposal,
  });
  const hours = route.answer_minutes >= 60 ? `${route.answer_minutes / 60} год` : `${route.answer_minutes} хв`;

  return (
    <form className="flex flex-col gap-2 border-t border-line pt-2" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <div className="text-[12px] font-semibold">Змінити маршрут</div>
      {initial && (
        <p className="rounded border border-amber-300 bg-amber-50 px-2 py-1 text-[12px]">
          Заповнено з пропозиції складу. Перевірте точку, за потреби вкажіть доплату перевізнику й надішліть запит.
        </p>
      )}
      <fieldset className="flex flex-col gap-1">
        {MODES.filter((m) => m.value !== "relocate_loading" || route.loading_allowed).map((m) => (
          <label key={m.value} className="flex items-start gap-2 text-[13px]">
            <input type="radio" name="route-mode" checked={mode === m.value} onChange={() => { setMode(m.value); setPoint(""); }} />
            <span>{m.label}<br /><span className="text-[11px] text-quiet">{m.hint}</span></span>
          </label>
        ))}
      </fieldset>
      <p className="text-[12px] text-quiet">
        Зараз: {mode === "relocate_loading" ? `завантаження — ${route.loading_point.name}` : `вивантаження — ${route.unloading_point.name}, одержувач ${route.consignee.title}`}
      </p>
      {error && <p className="text-[12px] text-red-700">{error.message}</p>}
      {mode === "redirect" && (
        <label className="flex flex-col gap-0.5">
          <span className="label">Новий вантажоодержувач</span>
          <select className="field" required value={consignee} onChange={(e) => { setConsignee(e.target.value); setPoint(""); }}>
            <option value="">— оберіть —</option>
            {(parties?.consignees ?? []).filter((c) => c.id !== route.consignee.id).map((c) => (
              <option key={c.id} value={c.id}>{c.title} ({c.code})</option>
            ))}
          </select>
          <span className="text-[11px] text-quiet">Платформа не перевіряє згоду нового одержувача: він отримає сповіщення й може відмовити в прийманні.</span>
        </label>
      )}
      <label className="flex flex-col gap-0.5">
        <span className="label">{mode === "relocate_loading" ? "Новий пункт навантаження" : "Новий пункт розвантаження"}</span>
        <select className="field" required value={point} onChange={(e) => setPoint(e.target.value)}>
          <option value="">— оберіть з довідника точок —</option>
          {points.map((p) => <option key={p.id} value={p.id}>{p.name} — {p.address}{p.verified ? "" : " (не перевірено)"}</option>)}
        </select>
        <span className="text-[11px] text-quiet">Немає потрібної точки — додайте її в розділі «Точки».</span>
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Примітка до точки для водія (ворота, контакт)</span>
        <input className="field" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <label className="flex flex-col gap-0.5">
          <span className="label">Доплата перевізнику, грн з ПДВ</span>
          <input className="field" inputMode="decimal" placeholder="0 — без доплати" value={rate} onChange={(e) => setRate(e.target.value)} />
        </label>
        <label className="flex flex-col gap-0.5">
          <span className="label">Як рахується</span>
          <select className="field" value={unit} onChange={(e) => setUnit(e.target.value)}>
            <option value="per_trip">за рейс</option>
            <option value="per_t">за тонну</option>
          </select>
        </label>
        <label className="flex flex-col gap-0.5">
          <span className="label">Додатковий пробіг, км</span>
          <input className="field" inputMode="numeric" value={extraKm} onChange={(e) => setExtraKm(e.target.value)} />
        </label>
      </div>
      {total != null && total > 0 && (
        <p className="text-[12px]">Доплата за рейс ≈ <b>{fmtUah(total)}</b>{unit === "per_t" && ` (${fmtNum(Number(route.tonnes), 3)} т)`}. Оформлюється додатковою угодою до договору-заявки.</p>
      )}
      <label className="flex flex-col gap-0.5">
        <span className="label">Причина</span>
        <textarea className="field h-14 py-1" required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Напр. термінал переповнений, черга дві доби" />
      </label>
      <p className="text-[11px] text-quiet">
        Перевізник відповідає протягом {hours}; з доплатою погоджує керівник або логіст, може один раз запропонувати свою доплату.
        Без відповіді запит протерміновується — машина їде за первинним маршрутом.
      </p>
      <div className="flex gap-2">
        <button className="btn" disabled={busy}>Надіслати запит перевізнику</button>
        <button type="button" className="btn-secondary" onClick={onCancel}>Назад</button>
      </div>
    </form>
  );
}

/** Подробиці запиту на переадресацію чи переїзд: доплата, зустрічна пропозиція, додаткова угода, «водій відкрив». */
export function RouteDetails({ c, tripId, busy, onAct }: {
  c: TripChange;
  tripId: number;
  busy: boolean;
  onAct: (c: TripChange, action: string, body?: Record<string, unknown>) => void;
}) {
  const [countering, setCountering] = useState(false);
  const [rate, setRate] = useState("");
  const [unit, setUnit] = useState<string>(c.surcharge_unit || "per_trip");
  const [note, setNote] = useState("");
  if (c.kind !== "redirect" && c.kind !== "relocate") return null;
  return (
    <div className="flex flex-col gap-1 text-[12px]">
      <div>
        Доплата: <b>{surchargeLine(c)}</b>
        {c.countered_at && c.proposed_rate != null && <span className="text-quiet"> · замовник пропонував {fmtNum(n(c.proposed_rate))}</span>}
        {c.countered_at && <span className="text-quiet"> · зустрічна пропозиція перевізника {fmtDateTime(c.countered_at)}{c.countered_by && ` (${c.countered_by})`}</span>}
        {c.extra_km != null && <span className="text-quiet"> · додатково {c.extra_km} км</span>}
      </div>
      {c.point_note && <div className="text-quiet">Примітка до точки: {c.point_note}</div>}
      {n(c.idle_hours) != null && (
        <div>Простій на попередній точці понад норму: {fmtNum(n(c.idle_hours))} год{n(c.idle_amount) != null && <> = <b>{fmtUah(n(c.idle_amount)!)}</b></>}</div>
      )}
      {c.addendum && c.addendum.visible && (
        <div className="flex flex-wrap items-center gap-2">
          <Link className="underline" href={`/cabinet/trips/${tripId}/addendum/${c.id}`}>Додаткова угода № {c.addendum.number}</Link>
          <span className="text-quiet">
            замовник: {c.addendum.customer_signed_at ? fmtDateTime(c.addendum.customer_signed_at) : "не підписав"} ·
            перевізник: {c.addendum.carrier_signed_at ? fmtDateTime(c.addendum.carrier_signed_at) : "не підписав"}
          </span>
          {c.addendum.can_sign && <button className="btn-secondary" disabled={busy} onClick={() => onAct(c, "sign-addendum")}>Підписати</button>}
        </div>
      )}
      {c.applied_at && c.driver_seen_at !== undefined && (
        <div className={c.driver_seen_at ? "text-quiet" : "text-amber-800"}>
          {c.driver_seen_at ? `Водій відкрив новий маршрут ${fmtDateTime(c.driver_seen_at)}` : "Водій ще не відкривав сторінку з новим маршрутом — зателефонуйте йому"}
        </div>
      )}
      {c.can_counter && !countering && (
        <button className="btn-secondary self-start" disabled={busy} onClick={() => setCountering(true)}>Запропонувати свою доплату</button>
      )}
      {countering && (
        <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); onAct(c, "counter", { surcharge_rate: rate, surcharge_unit: unit, note }); }}>
          <div className="flex flex-wrap gap-2">
            <input className="field w-40" required inputMode="decimal" placeholder="грн з ПДВ" value={rate} onChange={(e) => setRate(e.target.value)} />
            <select className="field w-32" value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="per_trip">за рейс</option>
              <option value="per_t">за тонну</option>
            </select>
          </div>
          <input className="field" placeholder="Пояснення (напр. +180 км, платна дорога)" value={note} onChange={(e) => setNote(e.target.value)} />
          <p className="text-[11px] text-quiet">Запропонувати свою доплату можна один раз; далі погоджує або відхиляє замовник.</p>
          <div className="flex gap-2">
            <button className="btn" disabled={busy}>Надіслати замовнику</button>
            <button type="button" className="btn-secondary" onClick={() => setCountering(false)}>Назад</button>
          </div>
        </form>
      )}
    </div>
  );
}

/** переадресація: доплата — форма складу (одержувач чи відправник): запропонувати замовнику іншу точку
 *  чи іншого одержувача з причиною. Запит перевізнику подає замовник одним натиском із підставленими даними. */
export function ProposeForm({ propose, busy, onSubmit, onCancel }: {
  propose: ProposeState;
  busy: boolean;
  onSubmit: (body: Record<string, unknown>) => void;
  onCancel: () => void;
}) {
  const { data: parties, error } = useApi<Parties>("catalog/parties");
  const modes = MODES.filter((m) => propose.modes.includes(m.value));
  const [mode, setMode] = useState<Mode>(modes[0]?.value ?? "redirect");
  const [consignee, setConsignee] = useState("");
  const [point, setPoint] = useState("");
  const [reason, setReason] = useState("");
  const points = usePointOptions(parties, mode, consignee, propose.loading_point.id, propose.unloading_point.id);
  const submit = () => onSubmit({
    kind: mode === "redirect" ? "redirect" : "relocate",
    stage: mode === "relocate_loading" ? "loading" : "unloading",
    point: Number(point), consignee: mode === "redirect" ? Number(consignee) : undefined, reason,
  });

  return (
    <form className="flex flex-col gap-2 border-t border-line pt-2" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <div className="text-[12px] font-semibold">Запропонувати замовнику зміну маршруту</div>
      <p className="text-[12px] text-quiet">
        Маршрут змінює замовник: він сторона договору з перевізником. Він отримає сповіщення з вашою пропозицією
        й одним натиском надішле запит перевізнику. Доки перевізник не погодить, машина їде за поточним маршрутом.
      </p>
      <fieldset className="flex flex-col gap-1">
        {modes.map((m) => (
          <label key={m.value} className="flex items-start gap-2 text-[13px]">
            <input type="radio" name="propose-mode" checked={mode === m.value} onChange={() => { setMode(m.value); setPoint(""); }} />
            <span>{m.label}<br /><span className="text-[11px] text-quiet">{m.hint}</span></span>
          </label>
        ))}
      </fieldset>
      {error && <p className="text-[12px] text-red-700">{error.message}</p>}
      {mode === "redirect" && (
        <label className="flex flex-col gap-0.5">
          <span className="label">Новий вантажоодержувач</span>
          <select className="field" required value={consignee} onChange={(e) => { setConsignee(e.target.value); setPoint(""); }}>
            <option value="">— оберіть —</option>
            {(parties?.consignees ?? []).filter((c) => c.id !== propose.consignee.id).map((c) => (
              <option key={c.id} value={c.id}>{c.title} ({c.code})</option>
            ))}
          </select>
        </label>
      )}
      <label className="flex flex-col gap-0.5">
        <span className="label">{mode === "relocate_loading" ? "Інший пункт навантаження" : "Інший пункт розвантаження"}</span>
        <select className="field" required value={point} onChange={(e) => setPoint(e.target.value)}>
          <option value="">— оберіть з довідника точок —</option>
          {points.map((p) => <option key={p.id} value={p.id}>{p.name} — {p.address}{p.verified ? "" : " (не перевірено)"}</option>)}
        </select>
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Причина</span>
        <textarea className="field h-14 py-1" required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Напр. термінал переповнений, приймаємо на терміналі Б" />
      </label>
      <div className="flex gap-2">
        <button className="btn" disabled={busy}>Надіслати замовнику</button>
        <button type="button" className="btn-secondary" onClick={onCancel}>Назад</button>
      </div>
    </form>
  );
}

/** Пропозиції складу в блоці «Запити на зміну»: замовнику — «Відкрити форму» і «Відхилити»; автору — стан. */
export function ProposalItem({ p, busy, onUse, onDismiss }: {
  p: RouteProposal;
  busy: boolean;
  onUse: (p: RouteProposal) => void;
  onDismiss: (p: RouteProposal, note: string) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  return (
    <li className="py-2 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">Пропозиція: {p.kind_display.toLowerCase()}</span>
        <span className={p.state === "open" ? "text-amber-800" : "text-quiet"}>{p.state_display}</span>
        <span className="text-[12px] text-quiet">{p.side_display} {p.company}{p.proposed_by && ` (${p.proposed_by})`} · {fmtDateTime(p.created_at)}</span>
      </div>
      <div>
        {p.stage === "loading" ? "Пункт навантаження" : "Пункт розвантаження"}: <b>{p.point.name}</b>, {p.point.address}
        {p.consignee && <> · одержувач <b>{p.consignee.title}</b></>}
      </div>
      <div className="text-[12px]">Причина: {p.reason}</div>
      {p.answer_note && <div className="text-[12px] text-quiet">Коментар замовника: {p.answer_note}</div>}
      {p.can_use && !rejecting && (
        <div className="mt-1 flex flex-wrap gap-2">
          <button className="btn" disabled={busy} onClick={() => onUse(p)}>Відкрити форму «Змінити маршрут»</button>
          <button className="btn-secondary" disabled={busy} onClick={() => setRejecting(true)}>Відхилити</button>
        </div>
      )}
      {rejecting && (
        <form className="mt-1 flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); onDismiss(p, note); }}>
          <input className="field" placeholder="Коментар для складу (необов’язково)" value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="flex gap-2">
            <button className="btn" disabled={busy}>Відхилити пропозицію</button>
            <button type="button" className="btn-secondary" onClick={() => setRejecting(false)}>Назад</button>
          </div>
        </form>
      )}
    </li>
  );
}
