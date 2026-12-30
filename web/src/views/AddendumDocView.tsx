"use client";

import { useParams } from "next/navigation";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { useAction } from "@/lib/useAction";
import { fmtDate, fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import type { ChangeRow } from "@/lib/types";

type Party = { title: string; code: string; address: string; iban: string; bank: string; vat: string; phone: string; email: string };
type Addendum = {
  id: number; trip_id: number; order_id: number; allocation_id: number;
  number: string; contract_number: string; contract_date: string; date: string | null;
  kind: string; kind_display: string; stage: string; ttn_number: string; after_loading: boolean;
  customer: Party; carrier: Party; changes: ChangeRow[]; reason: string; point_note: string; extra_km: number | null;
  surcharge_unit: string; surcharge_unit_display: string;
  /** Хвиля 4: умова доплати за тонну («остаточно — за вагою на вивантаженні»); порожньо для доплати за рейс */
  surcharge_terms?: string;
  /** null — посада не бачить сум (диспетчер) */
  surcharge_rate: number | string | null; surcharge_amount: number | string | null; tonnes: number | string;
  idle_hours: number | string | null; idle_amount: number | string | null; sees_money: boolean;
  customer_signed_at: string | null; carrier_signed_at: string | null; can_sign: boolean;
};

const HIDDEN = "приховано: суми бачать керівник, логіст і бухгалтер";
const n = (v: number | string | null | undefined) => (v == null || v === "" ? null : Number(v));

function PartyBlock({ role, p }: { role: string; p: Party }) {
  return (
    <div>
      <div className="font-semibold">{role}</div>
      <div>{p.title}</div>
      <div>Код: {p.code}{p.vat && `, ІПН ${p.vat}`}</div>
      <div>{p.address}</div>
      <div>IBAN {p.iban}{p.bank && `, ${p.bank}`}</div>
    </div>
  );
}

/** Додаткова угода до договору-заявки: переадресація чи переїзд рейсу з доплатою (задача 2.6).
 *  Дані угоди з платформи; юридичний текст — після погодження з юристом. Підпис — імітація (Вчасно — пізніше). */
export default function AddendumDocView() {
  const { id, req } = useParams<{ id: string; req: string }>();
  const { data: a, error, loading, reload } = useApi<Addendum>(`trip-changes/${req}/addendum`);
  const { run, busy, error: signError } = useAction(() => reload());
  if (!a) return <Loading error={error} loading={loading} />;
  const unit = a.surcharge_unit === "per_t" ? "грн/т" : "грн за рейс";
  const rate = n(a.surcharge_rate);
  const surcharge = !a.surcharge_unit ? "без доплати"
    : rate == null ? HIDDEN
      : a.surcharge_unit === "per_t"
        ? `${fmtNum(rate)} ${unit} × ${fmtNum(n(a.tonnes), 3)} т = ${fmtUah(n(a.surcharge_amount))} (з ПДВ, попередньо)`
        : `${fmtUah(rate)} за рейс (з ПДВ)`;
  const rows: [string, React.ReactNode][] = [
    ["Договір-заявка", `№ ${a.contract_number || "—"} від ${fmtDate(a.contract_date.slice(0, 10))}`],
    ["Рейс (ТТН)", `№ ${a.ttn_number}`],
    ["Зміна", a.kind_display],
    ...a.changes.map((c): [string, React.ReactNode] => [c.label, <span key={c.field}><s>{c.old || "—"}</s> → <b>{c.new}</b></span>]),
    ["Причина зміни", a.reason],
    ["Примітка до нової точки", a.point_note],
    ["Додатковий пробіг", a.extra_km != null ? `${a.extra_km} км` : ""],
    ["Доплата до фрахту", surcharge],
  ];
  // Для доплати за тонну — окрема умова угоди, видна й посадам без сум (рішення 29.12.2026, хвиля 3)
  const perTTerms = a.surcharge_terms || (a.surcharge_unit === "per_t" ? "Доплата за тонну остаточно — за вагою на вивантаженні." : "");
  if (perTTerms) rows.push(["Вага для доплати", perTTerms]);
  if (n(a.idle_hours) != null) {
    rows.push(["Простій на попередній точці понад норму", `${fmtNum(n(a.idle_hours))} год`
      + (a.sees_money ? (n(a.idle_amount) != null ? ` = ${fmtUah(n(a.idle_amount))}` : "") : `; сума — ${HIDDEN}`)
      + " (за умовами простою договору-заявки)"]);
  }
  rows.push(
    ["Решта умов", "Умови договору-заявки, не змінені цією угодою, діють без змін."],
    ["ТТН", a.after_loading ? "Зміна після завантаження — відмітка до тієї самої ТТН (накладна не переписується)" : "Зміна до завантаження — ТТН формується з новими даними"],
    ["Оплата доплати", "Окремим рядком до рахунку на фрахт за цей рейс (порядок виставлення — уточнюється)"],
  );

  return (
    <DocSheet back={{ href: `/cabinet/trips/${id}`, label: `рейс ${a.ttn_number}` }}>
      <h1 className="text-center text-[16px] font-bold">ДОДАТКОВА УГОДА № {a.number}</h1>
      <p className="mb-1 text-center">до договору-заявки № {a.contract_number || "—"} на перевезення вантажу автомобільним транспортом</p>
      <p className="mb-4 text-center">від {a.date ? fmtDate(a.date.slice(0, 10)) : "—"}</p>
      <div className="mb-4 grid grid-cols-2 gap-6">
        <PartyBlock role="Замовник" p={a.customer} />
        <PartyBlock role="Перевізник" p={a.carrier} />
      </div>
      <DocTable rows={rows} />
      <p className="mt-4 rounded border border-dashed border-neutral-400 p-2 text-[11px] text-neutral-700">
        Форма додаткової угоди й порядок зміни е-ТТН погоджуються з юристом. Цей документ містить дані зміни, сформовані на платформі «Шлях».
      </p>
      <Signatures parties={[
        { role: "Замовник", name: a.customer.title, signedAt: a.customer_signed_at },
        { role: "Перевізник", name: a.carrier.title, signedAt: a.carrier_signed_at },
      ]} />
      {a.can_sign && (
        <div className="mt-4 print:hidden">
          <button className="btn" disabled={busy} onClick={() => run(`trip-changes/${a.id}/sign-addendum`)}>Підписати (КЕП — імітація)</button>
          {signError && <p role="alert" className="mt-2 text-[12px] text-red-700">{signError}</p>}
        </div>
      )}
      <p className="mt-3 text-[10px] text-neutral-600">
        Стан на платформі: замовник — {a.customer_signed_at ? `підписав ${fmtDateTime(a.customer_signed_at)}` : "не підписав"};
        перевізник — {a.carrier_signed_at ? `підписав ${fmtDateTime(a.carrier_signed_at)}` : "не підписав"}.
      </p>
    </DocSheet>
  );
}
