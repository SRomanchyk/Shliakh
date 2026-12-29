"use client";

import { useEffect, useMemo, useState } from "react";
import { Badge } from "./ui";
import { initialFromProposal, ProposalItem, ProposeForm, RouteDetails, RouteForm, type RouteInitial } from "./TripRouteChange"; // переадресація
import { useApi } from "@/lib/api";
import { fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import { useAccess } from "@/lib/session";
import type { RouteProposal, TripChange, TripChanges as TripChangesData } from "@/lib/types";
import { useAction } from "@/lib/useAction";

const n = (v: number | string | null | undefined) => (v == null ? null : Number(v));

/** Умова скасування рейсу замовником для замовлення й договору-заявки (ПС-19). */
export function cancelTerms(percent: number | string | null | undefined): string {
  const p = n(percent);
  if (!p) return "до завантаження з причиною; компенсації холостої подачі немає";
  return `до завантаження з причиною; менш ніж за 12 год до початку завантаження — компенсація холостої подачі ${fmtNum(p)} % фрахту рейсу`;
}

/** Зміни після завантаження — відмітки до тієї самої ТТН (ПС-22): ТТН не переписується. */
export function ttnMarks(items: TripChange[]): TripChange[] {
  return items.filter((c) => c.after_loading && c.applied_at).sort((a, b) => (a.applied_at! < b.applied_at! ? -1 : 1));
}

function markText(c: TripChange): string {
  const who = c.decided_by ? `, погодив: ${c.decided_by}` : c.approver_side ? "" : ", погодження не потрібне";
  const where = c.lat != null && c.lng != null ? `, місце: ${fmtNum(n(c.lat), 5)}, ${fmtNum(n(c.lng), 5)}` : "";
  return `${fmtDateTime(c.applied_at, true)} — ${c.kind_display.toLowerCase()}: ${c.summary}. Причина: ${c.reason}. `
    + `Ініціював: ${c.requested_company}${c.requested_by ? ` (${c.requested_by})` : ""}${who}${where}`;
}

/** Відмітки до ТТН для картки рейсу й друкованої ТТН. Нічого не показує, якщо змін після завантаження немає. */
export function TtnMarks({ tripId, print = false }: { tripId: number; print?: boolean }) {
  const { data } = useApi<TripChangesData>(`trips/${tripId}/changes`);
  const marks = data ? ttnMarks(data.items) : [];
  if (marks.length === 0) return null;
  return (
    <div className={print ? "mt-5" : "mt-3 rounded border border-amber-200 bg-amber-50 px-3 py-2"}>
      <h3 className={print ? "mb-1 font-bold" : "label"}>Зміни після завантаження (відмітки до цієї ТТН; накладна не переписується)</h3>
      <ol className="list-decimal pl-5">
        {marks.map((c) => <li key={c.id}>{markText(c)}</li>)}
      </ol>
    </div>
  );
}

function ChangeItem({ c, tripId, busy, onAct }: {
  c: TripChange; tripId: number; busy: boolean;
  onAct: (c: TripChange, action: string, note?: string, body?: Record<string, unknown>) => void;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  return (
    <li className="flex flex-col gap-1 py-2 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-2">
        <Badge code={c.state}>{c.state_display}</Badge>
        <span className="font-semibold">{c.kind_display}</span>
        {c.after_loading && c.applied_at && <span className="badge bg-amber-100 text-amber-900">відмітка до ТТН</span>}
        <span className="ml-auto text-[12px] text-quiet">{fmtDateTime(c.created_at)}</span>
      </div>
      {c.changes.length > 0 && (
        <ul className="text-[13px]">
          {c.changes.map((r) => (
            <li key={r.field}>
              <span className="text-quiet">{r.label}:</span> <s className="text-quiet">{r.old || "—"}</s> → <b>{r.new}</b>
            </li>
          ))}
        </ul>
      )}
      <div className="text-[13px]">Причина: {c.reason}</div>
      <RouteDetails c={c} tripId={tripId} busy={busy} onAct={(x, action, body) => onAct(x, action, "", body)} />
      <div className="text-[12px] text-quiet">
        Запросив: {c.requested_side_display.toLowerCase()} {c.requested_company}{c.requested_by && ` (${c.requested_by})`}
        {" · "}погоджує: {c.approver_side_display.toLowerCase()}
      </div>
      {c.compensation_percent != null && c.kind === "cancel" && (
        <div className="text-[12px]">
          Компенсація холостої подачі: {fmtNum(n(c.compensation_percent))} % фрахту
          {c.compensation_amount != null && <> = <b>{fmtUah(n(c.compensation_amount))}</b></>}
          <span className="text-quiet"> · поки лише показується, резерв не змінюється</span>
        </div>
      )}
      {c.state === "pending" && c.deadline && (
        <div className="text-[12px] text-amber-800">
          Відповісти до {fmtDateTime(c.deadline)}.{" "}
          {c.kind === "cancel" ? "Без відповіді скасування набуде чинності."
            : c.kind === "redirect" || c.kind === "relocate" ? "Без відповіді запит протерміновується, машина їде за первинним маршрутом."
              : "Без відповіді запит протерміновується, екіпаж лишається."}
        </div>
      )}
      {c.decided_at && c.state !== "pending" && (
        <div className="text-[12px] text-quiet">
          {fmtDateTime(c.decided_at)}{c.decided_by && ` · ${c.decided_by}`}{c.decision_note && ` · ${c.decision_note}`}
        </div>
      )}
      {(c.can_approve || c.can_withdraw) && !rejecting && (
        <div className="mt-1 flex flex-wrap gap-2">
          {c.can_approve && (
            <>
              <button className="btn" disabled={busy} onClick={() => onAct(c, "approve")}>
                {c.kind === "cancel" ? "Підтвердити скасування" : "Погодити"}
              </button>
              <button className="btn-secondary" disabled={busy} onClick={() => setRejecting(true)}>Відхилити</button>
            </>
          )}
          {c.can_withdraw && (
            <button className="btn-secondary" disabled={busy} onClick={() => window.confirm("Відкликати запит?") && onAct(c, "withdraw")}>
              Відкликати
            </button>
          )}
        </div>
      )}
      {rejecting && (
        <form className="mt-1 flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); onAct(c, "reject", note); }}>
          <textarea className="field h-14 py-1" required minLength={3} placeholder="Чому відхиляєте" value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="flex gap-2">
            <button className="btn" disabled={busy}>Відхилити запит</button>
            <button type="button" className="btn-secondary" onClick={() => setRejecting(false)}>Назад</button>
          </div>
        </form>
      )}
    </li>
  );
}

/** Блок «Запити на зміну» в картці рейсу (ПС-21): заміна машини чи водія, скасування замовником,
 *  переадресація й переїзд (задача 2.6). */
export default function TripChanges({ tripId, onChanged }: { tripId: number; onChanged: () => void }) {
  const { data, reload } = useApi<TripChangesData>(`trips/${tripId}/changes`);
  const { canWrite } = useAccess();
  const [form, setForm] = useState<"crew" | "cancel" | "route" | "propose" | null>(null);
  // переадресація: доплата — форма замовника, заповнена з пропозиції складу
  const [initial, setInitial] = useState<RouteInitial | null>(null);
  const done = () => { reload(); onChanged(); setForm(null); setInitial(null); };
  const { run, busy, error } = useAction(done);
  const [tractor, setTractor] = useState<string>("");
  const [reason, setReason] = useState("");

  const option = useMemo(() => data?.crew_options.find((o) => String(o.id) === tractor) ?? null, [data, tractor]);

  // переадресація: доплата — посилання зі сповіщення «…?route_proposal=ID» одразу відкриває форму з даними пропозиції
  const [fromUrl, setFromUrl] = useState<number | null>(null);
  useEffect(() => {
    const id = Number(new URLSearchParams(window.location.search).get("route_proposal"));
    // eslint-disable-next-line react-hooks/set-state-in-effect -- адресу сторінки читаємо лише в браузері
    if (id > 0) setFromUrl(id);
  }, []);
  useEffect(() => {
    if (!fromUrl || !data) return;
    const p = data.route_proposals?.find((x) => x.id === fromUrl);
    if (p?.can_use && data.can_request_route && data.route) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- відкриваємо форму, щойно прийшли дані рейсу
      setInitial(initialFromProposal(p));
      setForm("route");
    }
    setFromUrl(null);
  }, [fromUrl, data]);

  if (!data) return null;
  const { items, can_request_crew: canCrew, can_request_cancel: canCancel } = data;
  const canRoute = !!data.can_request_route && !!data.route; // переадресація
  const proposals = data.route_proposals ?? []; // переадресація: доплата
  const canPropose = !!data.can_propose_route && !!data.propose;
  if (items.length === 0 && proposals.length === 0 && !(canWrite && (canCrew || canCancel || canRoute || canPropose))) return null;
  const openProposal = (p: RouteProposal) => { setInitial(initialFromProposal(p)); setForm("route"); };
  const pending = items.some((c) => c.state === "pending");
  const preview = data.cancel_preview;
  const act = (c: TripChange, action: string, note = "", body: Record<string, unknown> = {}) =>
    run(`trip-changes/${c.id}/${action}`, { note, ...body });
  const submit = (kind: "crew" | "cancel") =>
    run(`trips/${tripId}/changes`, kind === "crew" ? { kind, tractor: Number(tractor), reason } : { kind, reason });

  return (
    <section className={`sheet ${pending ? "border-amber-300" : ""}`}>
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Запити на зміну</h2>
      {items.length > 0 && (
        <ul className="mb-2 flex flex-col divide-y divide-line">
          {items.map((c) => <ChangeItem key={c.id} c={c} tripId={tripId} busy={busy} onAct={act} />)}
        </ul>
      )}

      {/* переадресація: доплата — пропозиції складу змінити маршрут */}
      {proposals.length > 0 && (
        <ul className="mb-2 flex flex-col divide-y divide-line border-b border-line">
          {proposals.map((p) => (
            <ProposalItem key={p.id} p={p} busy={busy} onUse={openProposal}
              onDismiss={(x, note) => run(`route-proposals/${x.id}/dismiss`, { note })} />
          ))}
        </ul>
      )}

      {canWrite && form === null && (canCrew || canCancel || canRoute || canPropose) && (
        <div className="flex flex-wrap gap-2">
          {canPropose && <button className="btn-secondary" onClick={() => setForm("propose")}>Запропонувати переадресацію</button>}
          {canRoute && <button className="btn-secondary" onClick={() => { setInitial(null); setForm("route"); }}>Змінити маршрут (переадресація, переїзд)</button>}
          {canCrew && <button className="btn-secondary" onClick={() => { setForm("crew"); setReason(""); setTractor(""); }}>Замінити машину чи водія</button>}
          {canCancel && <button className="btn-secondary" onClick={() => { setForm("cancel"); setReason(""); }}>Скасувати рейс</button>}
        </div>
      )}

      {form === "crew" && (
        <form className="flex flex-col gap-2 border-t border-line pt-2" onSubmit={(e) => { e.preventDefault(); submit("crew"); }}>
          <div className="text-[12px] font-semibold">Заміна машини чи водія</div>
          <p className="text-[12px] text-quiet">
            Лише свій автопарк. Причіп і водій беруться з прив’язок тягача — щоб змінити водія на тому самому тягачі,
            спершу оформіть нову прив’язку в «Автопарку».
            {data.crew_after_loading && " Вантаж уже завантажено: причіп змінити не можна, зміна стане відміткою до ТТН."}
          </p>
          <label className="flex flex-col gap-0.5">
            <span className="label">Тягач</span>
            <select className="field" required value={tractor} onChange={(e) => setTractor(e.target.value)}>
              <option value="">— оберіть —</option>
              {data.crew_options.map((o) => (
                <option key={o.id} value={o.id}>{o.plate} · {o.make_model}{o.current ? " (зараз у рейсі)" : ""}</option>
              ))}
            </select>
          </label>
          {option && (
            <div className="rounded border border-line bg-neutral-50 px-2 py-1.5 text-[13px]">
              <div>
                Причіп: {option.trailer ? `${option.trailer.plate}, ${option.trailer.body_display.toLowerCase()}` : <span className="text-red-700">не зчеплено</span>}
                {option.trailer && !option.trailer.body_matches && (
                  <span className="text-amber-800"> — інший кузов, ніж у замовленні ({data.order_body_display.toLowerCase()}): потрібна згода замовника</span>
                )}
              </div>
              <div>
                Водій: {option.driver ? option.driver.name : <span className="text-red-700">не прив’язано</span>}
                {option.driver && !option.driver.license_ok && <span className="text-red-700"> — посвідчення прострочене</span>}
              </div>
            </div>
          )}
          <label className="flex flex-col gap-0.5">
            <span className="label">Причина</span>
            <textarea className="field h-14 py-1" required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Напр. поломка тягача, водій захворів" />
          </label>
          <p className="text-[11px] text-quiet">
            Замовник, відправник, одержувач і ваш керівник отримають сповіщення. Старий водій перестане бачити рейс, новий — побачить
            за своїм посиланням; трекінг продовжиться в тому самому рейсі.
          </p>
          <div className="flex gap-2">
            <button className="btn" disabled={busy}>Замінити</button>
            <button type="button" className="btn-secondary" onClick={() => setForm(null)}>Назад</button>
          </div>
        </form>
      )}

      {form === "route" && data.route && (
        <RouteForm key={initial?.proposal ?? "new"} route={data.route} busy={busy} initial={initial}
          onCancel={() => { setForm(null); setInitial(null); }} onSubmit={(body) => run(`trips/${tripId}/changes`, body)} />
      )}
      {form === "propose" && data.propose && (
        <ProposeForm propose={data.propose} busy={busy} onCancel={() => setForm(null)}
          onSubmit={(body) => run(`trips/${tripId}/route-proposals`, body)} />
      )}

      {form === "cancel" && (
        <form className="flex flex-col gap-2 border-t border-line pt-2" onSubmit={(e) => { e.preventDefault(); submit("cancel"); }}>
          <div className="text-[12px] font-semibold text-red-800">Скасувати рейс</div>
          {preview && (
            <p className="text-[12px]">
              {preview.due
                ? <>До початку завантаження менше {preview.notice_hours} год: перевізнику належить компенсація холостої подачі
                    {" "}{fmtNum(n(preview.percent))} % фрахту{preview.amount != null && <> — <b>{fmtUah(n(preview.amount))}</b></>}.</>
                : n(preview.percent)
                  ? `Компенсація не належить: до початку завантаження понад ${preview.notice_hours} год.`
                  : "У замовленні компенсацію холостої подачі не задано."}
              <span className="text-quiet"> Початок завантаження вважаємо {fmtDateTime(preview.loading_start)}. Гроші поки лише показуються.</span>
            </p>
          )}
          <label className="flex flex-col gap-0.5">
            <span className="label">Причина</span>
            <textarea className="field h-14 py-1" required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Напр. одержувач переніс приймання" />
          </label>
          <p className="text-[11px] text-quiet">Перевізник підтверджує протягом 2 год; без відповіді скасування набуде чинності.</p>
          <div className="flex gap-2">
            <button className="btn" disabled={busy}>Надіслати запит на скасування</button>
            <button type="button" className="btn-secondary" onClick={() => setForm(null)}>Назад</button>
          </div>
        </form>
      )}
      {error && <p role="alert" className="mt-2 text-[12px] text-red-700">{error}</p>}
    </section>
  );
}
