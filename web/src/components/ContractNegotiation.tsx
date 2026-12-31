"use client";

import { useState } from "react";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";
import { Loading } from "./ui";

/** Узгодження договору-заявки до підпису (хвиля 5): чинна редакція, пропозиція змін, історія, дії.
 *  Права перевіряє сервер (api/contract_views.py); тут лише ховаємо кнопки. */

type TermSpec = { key: string; label: string; kind: "decimal" | "int" | "date" | "text"; money: boolean; optional: boolean };
type Terms = Record<string, string | null>;
type Change = { key: string; label: string; money: boolean; old: string | null; new: string | null; changed: boolean };
type Revision = {
  id: number; number: number; status: string; status_display: string; side: "customer" | "carrier" | null;
  company: string; author: string; created_at: string; comment: string;
  decided_at: string | null; decided_by: string; decision_comment: string; terms: Terms; changes: Change[];
};
type Negotiation = {
  allocation: number; my_side: "customer" | "carrier"; sees_money: boolean; can_negotiate: boolean; editable: boolean;
  contract_status: string; rate_unit_display: string;
  current: { number: number; at: string; terms: Terms };
  pending: Revision | null; revisions: Revision[]; spec: TermSpec[];
};

const HIDDEN = "приховано";

function show(spec: TermSpec | undefined, v: string | null, seesMoney: boolean): string {
  if (spec?.money && !seesMoney) return HIDDEN;
  if (v == null || v === "") return "—";
  if (!spec) return v;
  if (spec.kind === "date") return fmtDate(v);
  if (spec.kind === "decimal") return fmtNum(Number(v), 3);
  return v;
}

const STATUS_COLOR: Record<string, string> = {
  proposed: "bg-amber-100 text-amber-800",
  accepted: "bg-teal-light text-teal-dark",
  rejected: "bg-red-100 text-red-800",
  superseded: "bg-neutral-100 text-quiet",
  withdrawn: "bg-neutral-100 text-quiet",
};

/** Порівняння «було → стало» з підсвіткою змін. */
function ChangesTable({ changes, spec, seesMoney }: { changes: Change[]; spec: TermSpec[]; seesMoney: boolean }) {
  const by = Object.fromEntries(spec.map((s) => [s.key, s]));
  if (!changes.length) return null;
  return (
    <table className="mt-2 w-full text-[12px]">
      <thead>
        <tr className="text-left text-quiet">
          <th className="py-0.5 pr-2 font-normal">Умова</th>
          <th className="py-0.5 pr-2 font-normal">Було</th>
          <th className="py-0.5 font-normal">Стало</th>
        </tr>
      </thead>
      <tbody>
        {changes.map((c) => (
          <tr key={c.key} className="border-t border-line align-top">
            <td className="py-1 pr-2">{c.label}</td>
            <td className="py-1 pr-2 text-quiet line-through">{show(by[c.key], c.old, seesMoney)}</td>
            <td className="whitespace-pre-wrap py-1 font-semibold text-amber-800 bg-amber-50">{show(by[c.key], c.new, seesMoney)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Форма нової редакції: усі змінювані умови, заповнені поточними значеннями. */
function ProposeForm({ n, base, counter, onCancel, onDone }: {
  n: Negotiation; base: Terms; counter: boolean; onCancel: () => void; onDone: (n: Negotiation) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(
    Object.fromEntries(n.spec.map((s) => [s.key, base[s.key] ?? ""])),
  );
  const [comment, setComment] = useState("");
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string, v: string) => setValues((s) => ({ ...s, [k]: v }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setProblem(null);
    setErrors({});
    try {
      onDone(await api<Negotiation>(`allocations/${n.allocation}/revisions`, { method: "POST", body: { terms: values, comment } }));
    } catch (err) {
      if (err instanceof ApiError) {
        const d = err.data as { errors?: Record<string, string[]> } | undefined;
        if (d?.errors) setErrors(d.errors);
        setProblem(err.message);
      } else setProblem("Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  const cur = n.current.terms;
  return (
    <form onSubmit={submit} className="mt-3 rounded border border-amber-300 bg-amber-50/60 p-3 text-[12px]">
      <p className="mb-2 font-semibold">
        {counter ? "Ваша редакція замість пропозиції іншої сторони" : "Пропозиція змін до договору-заявки"}
      </p>
      <p className="mb-2 text-quiet">
        Змініть потрібні умови. Друга сторона побачить «було → стало» й погодить, відхилить чи запропонує свою
        редакцію. Ставка — {n.rate_unit_display}, з ПДВ.
      </p>
      <div className="grid grid-cols-1 gap-x-4 gap-y-2 sm:grid-cols-2">
        {n.spec.map((s) => {
          const changed = (values[s.key] ?? "") !== (cur[s.key] ?? "");
          const error = errors[s.key]?.[0];
          return (
            <label key={s.key} className={`flex flex-col gap-0.5 ${s.kind === "text" ? "sm:col-span-2" : ""}`}>
              <span className="label">{s.label}{changed && <span className="ml-1 text-amber-700">• змінено</span>}</span>
              {s.kind === "text" ? (
                <textarea className="field min-h-16" maxLength={3000} value={values[s.key]} onChange={(e) => set(s.key, e.target.value)}
                  placeholder="Напр. пломбування люків, заборона перевантаження в дорозі" />
              ) : (
                <input
                  className={`field ${changed ? "border-amber-500" : ""}`}
                  type={s.kind === "date" ? "date" : "text"}
                  inputMode={s.kind === "date" ? undefined : "decimal"}
                  value={values[s.key]}
                  placeholder={s.optional ? "не вказано" : ""}
                  onChange={(e) => set(s.key, e.target.value)}
                />
              )}
              {error && <span className="text-red-700">{error}</span>}
            </label>
          );
        })}
        <label className="flex flex-col gap-0.5 sm:col-span-2">
          <span className="label">Коментар для другої сторони</span>
          <input className="field" maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
        </label>
      </div>
      {problem && <p role="alert" className="mt-2 text-red-700">{problem}</p>}
      <div className="mt-3 flex gap-2">
        <button className="btn" disabled={busy}>Надіслати пропозицію</button>
        <button type="button" className="btn-secondary" onClick={onCancel}>Скасувати</button>
      </div>
    </form>
  );
}

export default function ContractNegotiation({ allocationId, onChanged }: { allocationId: string; onChanged: () => void }) {
  const { data, error, loading, reload } = useApi<Negotiation>(`allocations/${allocationId}/negotiation`);
  const [local, setLocal] = useState<Negotiation | null>(null);
  const [form, setForm] = useState<null | { base: Terms; counter: boolean }>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showHistory, setShowHistory] = useState(false);

  const n = local ?? data;
  if (!n) return <Loading error={error} loading={loading} />;
  const spec = n.spec;
  const pending = n.pending;
  const theirs = pending && pending.side !== n.my_side;

  function done(next: Negotiation) {
    setLocal(next);
    setForm(null);
    setRejecting(false);
    setReason("");
    reload();
    onChanged();
  }

  async function decide(path: string, body: object = {}) {
    setBusy(true);
    setProblem(null);
    try {
      done(await api<Negotiation>(path, { method: "POST", body }));
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mt-8 border-t border-dashed border-neutral-400 pt-4 print:hidden">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="text-[15px] font-semibold">Узгодження умов</h2>
        <span className="text-[12px] text-quiet">
          чинна редакція № {n.current.number} від {fmtDateTime(n.current.at, true)}
        </span>
      </div>
      {!n.editable && (
        <p className="mt-1 text-[12px] text-quiet">
          Договір підписано обома сторонами або замовлення закрито: умови вже не змінюються. Далі — запит на зміну
          рейсу чи додаткова угода.
        </p>
      )}
      {n.editable && !pending && (
        <p className="mt-1 text-[12px] text-quiet">
          Непогоджених пропозицій немає — договір можна підписувати. Підписується лише погоджена обома редакція; якщо
          змінити умови після підпису замовника, його підпис скинеться.
        </p>
      )}
      {!n.sees_money && <p className="mt-1 text-[12px] text-quiet">Суми приховано: їх бачать керівник, логіст і бухгалтер.</p>}

      {pending && (
        <div className="mt-3 rounded border border-amber-300 p-3">
          <div className="text-[13px] font-semibold">
            Редакція № {pending.number}: {theirs ? `пропонує ${pending.company}` : "ваша пропозиція чекає рішення іншої сторони"}
          </div>
          <div className="text-[12px] text-quiet">
            {pending.author} · {fmtDateTime(pending.created_at, true)}{pending.comment && ` · «${pending.comment}»`}
          </div>
          <ChangesTable changes={pending.changes} spec={spec} seesMoney={n.sees_money} />
          {n.can_negotiate && !form && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {theirs ? (
                <>
                  <button className="btn" disabled={busy}
                    onClick={() => window.confirm(`Погодити редакцію № ${pending.number}? Її умови стануть чинними.`) && decide(`contract-revisions/${pending.id}/accept`)}>
                    Погодити
                  </button>
                  <button className="btn-secondary" disabled={busy} onClick={() => setRejecting((v) => !v)}>Відхилити</button>
                  <button className="btn-secondary" disabled={busy} onClick={() => setForm({ base: pending.terms, counter: true })}>
                    Запропонувати свою редакцію
                  </button>
                </>
              ) : (
                <>
                  <button className="btn-secondary" disabled={busy} onClick={() => setForm({ base: pending.terms, counter: false })}>
                    Змінити пропозицію
                  </button>
                  <button className="btn-secondary" disabled={busy}
                    onClick={() => window.confirm("Відкликати вашу пропозицію змін?") && decide(`contract-revisions/${pending.id}/withdraw`)}>
                    Відкликати
                  </button>
                </>
              )}
            </div>
          )}
          {rejecting && (
            <form className="mt-2 flex flex-wrap items-end gap-2 text-[12px]"
              onSubmit={(e) => { e.preventDefault(); decide(`contract-revisions/${pending.id}/reject`, { comment: reason }); }}>
              <label className="flex min-w-64 flex-1 flex-col gap-0.5">
                <span className="label">Чому відхиляєте (побачить інша сторона)</span>
                <input className="field" maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
              </label>
              <button className="btn" disabled={busy || reason.trim().length < 3}>Відхилити</button>
            </form>
          )}
        </div>
      )}

      {n.can_negotiate && !pending && !form && (
        <button className="btn mt-3" onClick={() => setForm({ base: n.current.terms, counter: false })}>Запропонувати зміни</button>
      )}
      {form && <ProposeForm n={n} base={form.base} counter={form.counter} onCancel={() => setForm(null)} onDone={done} />}
      {problem && <p role="alert" className="mt-2 text-[12px] text-red-700">{problem}</p>}

      <button className="mt-3 text-[12px] underline" onClick={() => setShowHistory((v) => !v)}>
        {showHistory ? "Сховати історію редакцій" : `Історія редакцій (${n.revisions.length})`}
      </button>
      {showHistory && (
        <ol className="mt-2 flex flex-col gap-2">
          {n.revisions.map((r) => (
            <li key={r.id} className="rounded border border-line p-2 text-[12px]">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold">Редакція № {r.number}</span>
                <span className={`rounded px-1.5 py-px text-[11px] ${STATUS_COLOR[r.status] ?? ""}`}>{r.status_display}</span>
                <span className="text-quiet">
                  {r.company || "з даних угоди"}{r.author && `, ${r.author}`} · {fmtDateTime(r.created_at, true)}
                </span>
              </div>
              {r.comment && r.number > 1 && <div className="mt-0.5">Коментар: {r.comment}</div>}
              {r.decided_at && r.number > 1 && (
                <div className="mt-0.5 text-quiet">
                  {r.status_display}{r.decided_by && ` (${r.decided_by})`} {fmtDateTime(r.decided_at, true)}
                  {r.decision_comment && ` — «${r.decision_comment}»`}
                </div>
              )}
              <ChangesTable changes={r.changes} spec={spec} seesMoney={n.sees_money} />
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
