"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum } from "@/lib/format";
import { CanDo } from "@/lib/session";
import type { InvoiceParty, PlatformActDoc } from "@/lib/types";
import { useAction } from "@/lib/useAction";

const nf2 = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (v: number) => nf2.format(v);

export function ActParty({ p, missing }: { p: InvoiceParty; missing?: string }) {
  return (
    <>
      <div className="font-semibold">{p.name || "—"}</div>
      <div>код ЄДРПОУ / РНОКПП {p.code || "—"}{p.vat_number && `, ІПН ${p.vat_number}`}</div>
      <div>{p.address || "—"}</div>
      <div>р/р {p.iban || "—"}{p.bank && `, ${p.bank}`}</div>
      <div>{p.vat_payer ? "платник ПДВ" : "не є платником ПДВ"}</div>
      {missing && !p.configured && <div className="font-semibold text-red-700 print:text-black">{missing}</div>}
    </>
  );
}

const PLATFORM_MISSING = "Реквізити платформи не налаштовано: зверніться до оператора.";

/** Акт наданих послуг платформи за місяць: перелік рейсів, разом, ПДВ, підпис замовника (імітація КЕП). */
export default function PlatformActDocView() {
  const { id } = useParams<{ id: string }>();
  const { data: act, error, loading, reload } = useApi<PlatformActDoc>(`platform-acts/${id}`);
  const action = useAction(reload);
  const [objecting, setObjecting] = useState(false);
  const [text, setText] = useState("");
  if (!act) return <Loading error={error} loading={loading} />;
  const back = { href: "/cabinet/finance", label: "Фінанси" };
  const open = act.state === "issued";

  return (
    <>
      <div className="mx-auto mt-3 max-w-[210mm] space-y-2 px-3 print:hidden">
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <span>Стан: <b>{act.state_display}</b>{act.signed_at && `, ${new Date(act.signed_at).toLocaleString("uk-UA")}`}</span>
          {act.accept_deadline && <span className="text-quiet">Без підпису й зауважень — прийнятий з {fmtDate(act.accept_deadline)}.</span>}
          {act.invoice_number && (
            <Link className="ml-auto" href={`/cabinet/finance/acts/${act.id}/invoice`}>Рахунок за місяць № {act.invoice_number}</Link>
          )}
        </div>
        {act.objection && <p className="text-[13px]">Зауваження ({fmtDate(act.objected_at)}): {act.objection}</p>}
        {(open || act.state === "objected") && act.can_sign && (
          <div className="flex flex-wrap items-start gap-2">
            <CanDo hide>
              <button className="btn" disabled={action.busy} title="Імітація КЕП: справжній підпис — через Вчасно ЕДО"
                onClick={() => action.run(`platform-acts/${act.id}/sign`)}>
                Підписати акт
              </button>
            </CanDo>
            {open && !objecting && (
              <CanDo hide>
                <button className="btn-secondary" onClick={() => setObjecting(true)}>Є зауваження</button>
              </CanDo>
            )}
            {objecting && (
              <form className="flex w-full flex-wrap gap-2" onSubmit={async (e) => {
                e.preventDefault();
                if (await action.run(`platform-acts/${act.id}/object`, { text })) setObjecting(false);
              }}>
                <input className="field min-w-0 flex-1" placeholder="Що не так: рейс, вага, ставка…" value={text}
                  aria-label="Зауваження до акта" onChange={(e) => setText(e.target.value)} />
                <button className="btn" disabled={action.busy || text.trim().length < 5}>Надіслати оператору</button>
                <button type="button" className="btn-secondary" onClick={() => setObjecting(false)}>Скасувати</button>
              </form>
            )}
          </div>
        )}
        {action.error && <p role="alert" className="text-red-700">{action.error}</p>}
      </div>

      <DocSheet back={back}>
        <div className="flex items-start justify-between text-[10px] text-neutral-600">
          <div>Сформовано на платформі «Шлях»<br />за {act.period_title}</div>
          <div className="text-right">Номер, дата, суми й реквізити<br />зафіксовані при формуванні</div>
        </div>
        <h1 className="mt-4 text-center text-[16px] font-bold">АКТ НАДАНИХ ПОСЛУГ № {act.number}</h1>
        <p className="mb-4 text-center">від {fmtDate(act.date)}, за період {act.period_text}</p>

        <DocTable rows={[
          ["Виконавець", <ActParty key="i" p={act.issuer} missing={PLATFORM_MISSING} />],
          ["Замовник", <ActParty key="p" p={act.payer} />],
          ["Послуга", "Послуги платформи «Шлях» з організації угод перевезення вантажів (плата за тонну ваги рейсу)"],
        ]} />

        <table className="mt-5 w-full border-collapse text-center">
          <thead>
            <tr className="bg-neutral-50">
              {["№", "ТТН", "Доставлено", "Маршрут", "Тонн", "Ставка, грн/т", "Тариф", `Сума${act.vat_payer ? " з ПДВ" : ""}, грн`].map((h) => (
                <th key={h} className="border border-neutral-400 px-1 py-1 font-semibold">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {act.lines.map((l, i) => (
              <tr key={l.invoice_id}>
                <td className="border border-neutral-400 px-1 py-1">{i + 1}</td>
                <td className="border border-neutral-400 px-1 py-1 whitespace-nowrap">
                  <Link href={`/cabinet/trips/${l.trip_id}`} className="print:text-black print:no-underline">{l.ttn_number}</Link>
                </td>
                <td className="border border-neutral-400 px-1 py-1 whitespace-nowrap">
                  {fmtDate(l.delivered_on)}{l.earlier_period && <div className="text-[10px]">попередній період</div>}
                </td>
                <td className="border border-neutral-400 px-1 py-1 text-left">{l.route}</td>
                <td className="border border-neutral-400 px-1 py-1">{fmtNum(l.tonnes, 3)}</td>
                <td className="border border-neutral-400 px-1 py-1">{l.fee_per_t == null ? "% від фрахту" : money(l.fee_per_t)}</td>
                <td className="border border-neutral-400 px-1 py-1 text-left text-[11px]">
                  {l.tariff}{l.paid_by_reserve && <div className="text-neutral-600">сплачено з резерву</div>}
                </td>
                <td className="border border-neutral-400 px-1 py-1 whitespace-nowrap">{money(l.total)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <table className="mt-2 ml-auto border-collapse">
          <tbody>
            <tr><th className="px-2 py-0.5 text-right font-normal">Рейсів: {act.trips_count}, тонн:</th><td className="px-2 py-0.5 text-right">{fmtNum(act.tonnes, 3)}</td></tr>
            <tr><th className="px-2 py-0.5 text-right font-semibold">Разом:</th><td className="px-2 py-0.5 text-right font-semibold whitespace-nowrap">{money(act.total)} грн</td></tr>
            <tr>
              <th className="px-2 py-0.5 text-right font-normal">{act.vat_payer ? "У тому числі ПДВ 20 %:" : "ПДВ:"}</th>
              <td className="px-2 py-0.5 text-right whitespace-nowrap">{act.vat_payer ? `${money(act.vat)} грн` : "без ПДВ"}</td>
            </tr>
            <tr><th className="px-2 py-0.5 text-right font-normal">Сплачено з резервів рейсів:</th><td className="px-2 py-0.5 text-right whitespace-nowrap">{money(act.reserved_total)} грн</td></tr>
            <tr><th className="px-2 py-0.5 text-right font-normal">До сплати{act.invoice_number ? ` за рахунком № ${act.invoice_number}` : ""}:</th><td className="px-2 py-0.5 text-right whitespace-nowrap">{money(act.due_total)} грн</td></tr>
          </tbody>
        </table>
        <p className="mt-3">
          Загальна вартість наданих послуг: <span className="font-semibold">{act.total_in_words}</span>
          {act.vat_payer ? `, у тому числі ПДВ: ${act.vat_in_words.charAt(0).toLowerCase()}${act.vat_in_words.slice(1)}.` : ", без ПДВ."}
        </p>
        <p className="mt-2 text-[11px] text-neutral-700">
          Послуги надано в повному обсязі; сторони претензій щодо обсягу, якості й строків не мають. Акт зводить рахунки на
          послуги платформи за рейсами місяця й не є окремим нарахуванням. Рейси власним транспортом замовника платою
          платформи не обкладаються й до акта не входять.
          {Number(act.free_tonnes) > 0 && ` Пільговий тариф (0 грн/т) застосовано до ${fmtNum(act.free_tonnes, 3)} т.`}
        </p>

        <Signatures parties={[
          { role: "Виконавець", name: act.issuer.name || "Платформа «Шлях»", signedAt: false },
          {
            role: "Замовник",
            name: act.payer.name + (act.signed_by ? ` (${act.signed_by})` : ""),
            signedAt: act.signed_at ?? (act.accepted_at ? true : null),
          },
        ]} />
        {act.accepted_at && (
          <p className="mt-2 text-[10px] text-neutral-600">
            Акт прийнято без зауважень {new Date(act.accepted_at).toLocaleDateString("uk-UA")}: замовник не підписав і не заявив зауважень у встановлений строк.
          </p>
        )}
      </DocSheet>
    </>
  );
}
