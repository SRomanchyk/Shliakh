"use client";

import { useState } from "react";
import { fmtUah } from "@/lib/format";
import { useAction } from "@/lib/useAction";
import type { Insurance } from "@/lib/types";

/** Страхування вантажу замовлення: поліс діє для кожного рейсу. Поки дані вносить замовник вручну;
 *  справжнє страхування підключиться після договору зі страховою. */
export default function OrderInsurance({ order, canEdit, onSaved }: {
  order: Insurance & { id: number };
  canEdit: boolean;
  onSaved: () => void;
}) {
  const { run, busy, error } = useAction(onSaved);
  const [editing, setEditing] = useState(false);
  const [insured, setInsured] = useState(order.insured);
  const [sum, setSum] = useState("");
  const [insurer, setInsurer] = useState("");
  const [policy, setPolicy] = useState("");

  const start = () => {
    setInsured(true);
    setSum(order.insured_sum != null ? String(order.insured_sum) : "");
    setInsurer(order.insurer);
    setPolicy(order.policy_number);
    setEditing(true);
  };

  return (
    <div className="mt-3 border-t border-line pt-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="label">Страхування вантажу</span>
        {order.insured ? (
          <span>
            Застраховано{order.insured_sum != null && ` на ${fmtUah(order.insured_sum)}`} · {order.insurer}, поліс № {order.policy_number}
          </span>
        ) : (
          <span className="text-quiet">не застраховано</span>
        )}
        {canEdit && !editing && (
          <button className="btn-secondary" onClick={start}>{order.insured ? "Змінити" : "Вказати поліс"}</button>
        )}
      </div>
      {editing && (
        <form
          className="mt-2 flex flex-col gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            const ok = await run(`orders/${order.id}/insurance`, insured
              ? { insured: true, insured_sum: sum, insurer, policy_number: policy }
              : { insured: false });
            if (ok) setEditing(false);
          }}
        >
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={insured} onChange={(e) => setInsured(e.target.checked)} />
            Вантаж застраховано
          </label>
          {insured && (
            <div className="grid gap-2 sm:grid-cols-3">
              <label className="flex flex-col gap-0.5">
                <span className="label">Страхова сума, грн</span>
                <input className="field" inputMode="decimal" required value={sum} onChange={(e) => setSum(e.target.value)} />
              </label>
              <label className="flex flex-col gap-0.5">
                <span className="label">Страховик</span>
                <input className="field" required maxLength={200} value={insurer} onChange={(e) => setInsurer(e.target.value)} />
              </label>
              <label className="flex flex-col gap-0.5">
                <span className="label">№ поліса</span>
                <input className="field" required maxLength={50} value={policy} onChange={(e) => setPolicy(e.target.value)} />
              </label>
            </div>
          )}
          <p className="text-[12px] text-quiet">
            Поліс оформлюєте самостійно у страховій; тут — лише його дані для ТТН і учасників рейсу. Страхування через
            платформу з’явиться після договору зі страховою.
          </p>
          {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
          <div className="flex gap-2">
            <button className="btn" disabled={busy}>Зберегти</button>
            <button type="button" className="btn-secondary" onClick={() => setEditing(false)}>Скасувати</button>
          </div>
        </form>
      )}
    </div>
  );
}
