"use client";

import Link from "next/link";
import { Badge } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDateTime, fmtUah } from "@/lib/format";
import type { Compensation, TripCompensations as Data } from "@/lib/types";
import { useAction } from "@/lib/useAction";

const DOC_LABEL = { claim: "Претензія", act: "Акт врегулювання" } as const;

/** Підпис і спосіб компенсації — кнопки сторін договору. */
function Actions({ c, insured, onDone }: { c: Compensation; insured: boolean; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const a = c.actions;
  if (!a.sign_customer && !a.sign_carrier && !a.method) return null;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-2">
      {a.method && (
        <label className="flex items-center gap-1 text-[12px]">
          <span className="label">Спосіб</span>
          <select className="field" value={c.method} disabled={busy}
            onChange={(e) => run(`compensations/${c.id}/method`, { method: e.target.value })}>
            <option value="withhold">утримання з фрахту</option>
            <option value="separate">окрема оплата перевізником</option>
            {insured && <option value="insurance">страхове відшкодування</option>}
          </select>
        </label>
      )}
      {a.sign_customer && (
        <button className="btn" disabled={busy}
          onClick={() => window.confirm("Підписати акт як замовник?") && run(`compensations/${c.id}/sign`, { role: "customer" })}>
          Підписати акт (замовник)
        </button>
      )}
      {a.sign_carrier && (
        <button className="btn" disabled={busy}
          onClick={() => window.confirm("Підписати акт як перевізник?") && run(`compensations/${c.id}/sign`, { role: "carrier" })}>
          Підписати акт (перевізник)
        </button>
      )}
      {error && <p role="alert" className="w-full text-[12px] text-red-700">{error}</p>}
    </div>
  );
}

/** Компенсації рейсу (задача 2.7): претензія перевізнику, акт врегулювання, коригування простою.
 *  Бачать лише замовник і перевізник (посади, що бачать суми). Гроші поки лише показуються. */
export default function TripCompensations({ tripId }: { tripId: number }) {
  const { data, reload } = useApi<Data>(`trips/${tripId}/compensations`);
  const claim = useAction(reload);
  if (!data || (data.items.length === 0 && data.can_claim.length === 0)) return null;
  return (
    <section className="sheet">
      <h2 className="mb-1 text-[13px] font-semibold text-plum">Компенсації</h2>
      {data.can_claim.map((d) => (
        <div key={d.id} className="mb-2 flex flex-wrap items-center gap-2 text-[12px]">
          <span>Спір «{d.reason_display}»{d.claim_amount != null && ` на ${fmtUah(d.claim_amount)}`}: можна пред’явити претензію перевізнику.</span>
          <button className="btn-secondary" disabled={claim.busy} onClick={() => claim.run(`disputes/${d.id}/claim`)}>Сформувати претензію</button>
        </div>
      ))}
      {claim.error && <p role="alert" className="text-[12px] text-red-700">{claim.error}</p>}
      <ul className="flex flex-col divide-y divide-line">
        {data.items.map((c) => (
          <li key={c.id} className="flex flex-col gap-1 py-2 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-center gap-2">
              <Badge code={c.state}>{c.state_display}</Badge>
              <span className="font-semibold">{c.kind_display} № {c.number}</span>
              <span className="ml-auto whitespace-nowrap font-semibold">{fmtUah(c.amount ?? c.claimed_amount ?? 0)}</span>
            </div>
            {c.state !== "claim" && c.state !== "cancelled" && (
              <div className="text-[12px] text-quiet">
                {c.kind === "idle"
                  ? `Коригування до рахунку на фрахт: ${c.payer === "customer" ? "доплата замовника" : "зменшення простою"}.`
                  : `${c.method_display}: утримується ${fmtUah(c.withheld_amount)}${Number(c.separate_amount) > 0 ? `, окремою вимогою ${fmtUah(c.separate_amount)}` : ""}.`}
                {" "}Підписали: {[c.customer_signed_at && "замовник", c.carrier_signed_at && "перевізник"].filter(Boolean).join(", ") || "ще ніхто"}
                {c.state === "settlement" && c.settlement_due_at && ` · підписати до ${fmtDateTime(c.settlement_due_at, true)}`}
                {c.accepted_by_silence && " · прийнято мовчанням після рішення оператора"}
              </div>
            )}
            <div className="flex flex-wrap gap-x-3 text-[12px]">
              {c.docs.map((doc) => (
                <Link key={doc} href={`/cabinet/trips/${tripId}/compensation/${c.id}/${doc}`}>
                  {c.kind === "idle" && doc === "act" ? "Коригування простою" : DOC_LABEL[doc]}
                </Link>
              ))}
            </div>
            <Actions c={c} insured={data.insured} onDone={reload} />
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[11px] text-quiet">
        Рахунки не змінюються: компенсація — окремими документами. Утримання з фрахту поки лише показується у «Фінансах» — банк ще не підключено.
      </p>
    </section>
  );
}
