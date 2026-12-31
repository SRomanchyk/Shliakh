"use client";

import { useParams } from "next/navigation";
import DocSheet, { DocTable } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum } from "@/lib/format";
import type { PlatformActDoc } from "@/lib/types";
import { ActParty } from "./PlatformActDocView";

const nf2 = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (v: number) => nf2.format(v);

/** Рахунок платформи за місяць — лише на рейси без резерву (плата за решту вже сплачена з резерву). */
export default function PlatformMonthInvoiceView() {
  const { id } = useParams<{ id: string }>();
  const { data: act, error, loading } = useApi<PlatformActDoc>(`platform-acts/${id}`);
  if (!act) return <Loading error={error} loading={loading} />;
  const back = { href: `/cabinet/finance/acts/${act.id}`, label: `акт № ${act.number}` };
  if (!act.invoice_number) {
    return (
      <DocSheet back={back}>
        <p>За {act.period_title} уся плата платформи сплачена з резервів рейсів — рахунку за місяць немає.</p>
      </DocSheet>
    );
  }

  return (
    <DocSheet back={back}>
      <div className="flex items-start justify-between text-[10px] text-neutral-600">
        <div>Сформовано на платформі «Шлях»<br />до акта № {act.number} за {act.period_title}</div>
        <div className="text-right">{act.invoice_paid_at ? `Оплачено ${new Date(act.invoice_paid_at).toLocaleDateString("uk-UA")}` : "Номер, дата й сума зафіксовані"}</div>
      </div>
      <h1 className="mt-4 text-center text-[16px] font-bold">РАХУНОК НА ОПЛАТУ № {act.invoice_number}</h1>
      <p className="mb-4 text-center">від {fmtDate(act.date)}</p>

      <DocTable rows={[
        ["Платформа (виконавець)", <ActParty key="i" p={act.issuer}
          missing="Реквізити платформи не налаштовано: оплату за цим рахунком не проводьте, зверніться до оператора." />],
        ["Замовник (платник)", <ActParty key="p" p={act.payer} />],
        ["Підстава", `Акт наданих послуг № ${act.number} від ${fmtDate(act.date)}`],
      ]} />

      <table className="mt-5 w-full border-collapse text-center">
        <thead>
          <tr className="bg-neutral-50">
            {["№", "Найменування", "Тонн", "Ціна, грн/т", `Сума${act.vat_payer ? " з ПДВ" : ""}, грн`].map((h) => (
              <th key={h} className="border border-neutral-400 px-1 py-1 font-semibold">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {act.due_lines.map((l, i) => (
            <tr key={l.invoice_id}>
              <td className="border border-neutral-400 px-1 py-1">{i + 1}</td>
              <td className="border border-neutral-400 px-1 py-1 text-left">
                Послуги платформи «Шлях» з організації угоди за рейсом ТТН № {l.ttn_number} від {fmtDate(l.trip_date)}, {l.route}
              </td>
              <td className="border border-neutral-400 px-1 py-1">{fmtNum(l.tonnes, 3)}</td>
              <td className="border border-neutral-400 px-1 py-1">{l.fee_per_t == null ? "—" : money(l.fee_per_t)}</td>
              <td className="border border-neutral-400 px-1 py-1 whitespace-nowrap">{money(l.total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <table className="mt-2 ml-auto border-collapse">
        <tbody>
          <tr><th className="px-2 py-0.5 text-right font-semibold">Разом до сплати:</th><td className="px-2 py-0.5 text-right font-semibold whitespace-nowrap">{money(act.due_total)} грн</td></tr>
          <tr>
            <th className="px-2 py-0.5 text-right font-normal">{act.vat_payer ? "У тому числі ПДВ 20 %:" : "ПДВ:"}</th>
            <td className="px-2 py-0.5 text-right whitespace-nowrap">{act.vat_payer ? `${money(act.due_vat)} грн` : "без ПДВ"}</td>
          </tr>
        </tbody>
      </table>
      <p className="mt-3">
        Всього до сплати: <span className="font-semibold">{act.due_in_words}</span>
        {act.vat_payer ? `, у тому числі ПДВ: ${act.due_vat_in_words.charAt(0).toLowerCase()}${act.due_vat_in_words.slice(1)}.` : ", без ПДВ."}
      </p>
      <p className="mt-2 text-[11px] text-neutral-700">
        До рахунку входять лише рейси без резерву оплати; плата платформи за рейси з резервом ({money(act.reserved_total)} грн)
        уже сплачена з резерву. Цей рахунок замінює окремі рахунки на послуги платформи за цими рейсами — сплачувати їх
        окремо не потрібно.
      </p>
    </DocSheet>
  );
}
