"use client";

import Link from "next/link";
import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import { DateRange } from "@/components/ui";
import { useApi, withParams } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { Counterparty } from "@/lib/types";

const today = () => new Date().toISOString().slice(0, 10);
const yearStart = () => `${new Date().getFullYear()}-01-01`;

/** Акт звірки взаєморозрахунків за період: з контрагентом (фрахт) або з платформою (послуги платформи).
 *  counterpartyId — у картці контрагента (вибір не потрібен). */
export default function ReconciliationForm({ counterpartyId }: { counterpartyId?: number }) {
  const { company } = useSession();
  const [target, setTarget] = useState<string>(counterpartyId ? String(counterpartyId) : "");
  const [range, setRange] = useState({ from: yearStart(), to: today() });
  const { data: list } = useApi<Counterparty[]>(counterpartyId ? null : "counterparties");
  // звірка грошей — лише з тими, з ким є фрахт: замовники й перевізники
  const options = (list ?? []).filter((c) => c.roles.some((r) => r.code === "customer" || r.code === "carrier"));
  const params = { counterparty: target, date_from: range.from, date_to: range.to };
  const ready = !!target && !!range.from && !!range.to;

  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Акт звірки взаєморозрахунків</h2>
      <div className="flex flex-wrap items-center gap-2">
        {!counterpartyId && (
          <select className="field w-full sm:w-64" aria-label="З ким звірка" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">— оберіть контрагента —</option>
            {company.is_customer && <option value="platform">Платформа «Шлях» (послуги платформи)</option>}
            {options.map((c) => (
              <option key={c.id} value={c.id}>{c.title}</option>
            ))}
          </select>
        )}
        <DateRange label="Період" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
        {ready ? (
          <>
            <Link className="btn" href={withParams("/cabinet/finance/reconciliation", params)}>Сформувати</Link>
            <ExcelLink report="reconciliation" params={params} />
          </>
        ) : (
          <span className="text-[12px] text-quiet">Оберіть, з ким звірка, і період.</span>
        )}
      </div>
      <p className="mt-2 text-[12px] text-quiet">
        Сальдо на початок, рахунки й оплати з резерву за період, сальдо на кінець — з обох боків. Обидві сторони працюють
        з даними платформи, тому їхні цифри збігаються. Простій, сплачений поза платформою, у звірку не потрапляє.
      </p>
    </section>
  );
}
