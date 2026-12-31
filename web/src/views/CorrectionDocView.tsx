"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import DocSheet, { DocTable } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum } from "@/lib/format";
import type { InvoiceCorrectionDoc, InvoiceParty } from "@/lib/types";

const nf2 = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (v: number | string) => nf2.format(Number(v));
const signed = (v: number | string) => (Number(v) > 0 ? "+" : Number(v) < 0 ? "−" : "") + money(Math.abs(Number(v)));

function Party({ p }: { p: InvoiceParty }) {
  return (
    <>
      <div className="font-semibold">{p.name || "—"}</div>
      <div>код ЄДРПОУ / РНОКПП {p.code || "—"}{p.vat_number && `, ІПН ${p.vat_number}`}</div>
      <div>{p.address || "—"}</div>
      <div>р/р {p.iban || "—"}{p.bank && `, ${p.bank}`}</div>
      <div>{p.vat_payer ? "платник ПДВ" : "не є платником ПДВ"}</div>
    </>
  );
}

const cell = "border border-neutral-400 px-1 py-1";

/** Коригування до рахунку (хвиля 6): було / стало / різниця, причина й підстава. Рахунок не переписується. */
export default function CorrectionDocView() {
  const { id, cid } = useParams<{ id: string; cid: string }>();
  const { data: c, error, loading } = useApi<InvoiceCorrectionDoc>(`trips/${id}/corrections/${cid}`);
  if (!c) return <Loading error={error} loading={loading} />;
  const back = { href: `/cabinet/trips/${c.trip.id}`, label: `рейс ${c.trip.ttn_number}` };
  const issuerRole = c.issuer_is_platform ? "Платформа (виконавець)" : "Перевізник (виконавець)";
  const diff = Number(c.difference);
  const withVat = c.vat_payer ? " з ПДВ" : "";

  return (
    <DocSheet back={back}>
      <div className="flex items-start justify-between text-[10px] text-neutral-600">
        <div>Сформовано на платформі «Шлях»<br />за рейсом ТТН № {c.trip.ttn_number}, замовлення №{c.trip.order_number}</div>
        <div className="text-right">Рахунок не змінюється:<br />різниця — цим документом</div>
      </div>
      <h1 className="mt-4 text-center text-[16px] font-bold">КОРИГУВАННЯ № {c.number}</h1>
      <p className="mb-1 text-center">від {fmtDate(c.date)}</p>
      <p className="mb-4 text-center text-[11px] text-neutral-700">
        до рахунку на оплату № {c.invoice_number} від {fmtDate(c.invoice_date)} ({c.kind_display.toLowerCase()})
        {c.act_number && <>, акт № {c.act_number}, рядок ТТН № {c.ttn_number}</>}
        {c.freight_bill_id && (
          <span className="print:hidden"> · <Link href={`/cabinet/finance/freight-bills/${c.freight_bill_id}`}>відкрити рахунок і акт</Link></span>
        )}
      </p>

      <DocTable rows={[
        [issuerRole, <Party key="i" p={c.issuer} />],
        ["Замовник (платник)", <Party key="p" p={c.payer} />],
        ["Договір", c.contract_number ? `Договір-заявка № ${c.contract_number}` : "Договір перевезення на платформі «Шлях»"],
        ["Причина коригування", c.reason_display],
        ["Підстава", (
          <span key="b">
            {c.basis}
            {c.compensation && (
              <span className="print:hidden">
                {" "}(<Link href={`/cabinet/trips/${c.trip.id}/compensation/${c.compensation.id}/act`}>акт № {c.compensation.number}</Link>)
              </span>
            )}
          </span>
        )],
      ]} />

      <table className="mt-5 w-full border-collapse text-center text-[11px]">
        <thead>
          <tr className="bg-neutral-50">
            <th rowSpan={2} className={`${cell} font-semibold`}>№</th>
            <th rowSpan={2} className={`${cell} font-semibold`}>Найменування</th>
            <th rowSpan={2} className={`${cell} font-semibold`}>Од.</th>
            <th colSpan={3} className={`${cell} font-semibold`}>Було</th>
            <th colSpan={3} className={`${cell} font-semibold`}>Стало</th>
            <th rowSpan={2} className={`${cell} font-semibold`}>Різниця{withVat}, грн</th>
          </tr>
          <tr className="bg-neutral-50">
            {["К-сть", `Ціна${withVat}`, `Сума${withVat}`, "К-сть", `Ціна${withVat}`, `Сума${withVat}`].map((h, i) => (
              <th key={i} className={`${cell} font-semibold`}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {c.rows.map((r, i) => (
            <tr key={i}>
              <td className={cell}>{i + 1}</td>
              <td className={`${cell} text-left`}>{r.description}</td>
              <td className={cell}>{r.unit}</td>
              <td className={cell}>{r.before ? fmtNum(Number(r.before.quantity), 3) : "—"}</td>
              <td className={`${cell} whitespace-nowrap`}>{r.before ? money(r.before.price) : "—"}</td>
              <td className={`${cell} whitespace-nowrap`}>{r.before ? money(r.before.total) : "—"}</td>
              <td className={cell}>{r.after ? fmtNum(Number(r.after.quantity), 3) : "—"}</td>
              <td className={`${cell} whitespace-nowrap`}>{r.after ? money(r.after.price) : "—"}</td>
              <td className={`${cell} whitespace-nowrap`}>{r.after ? money(r.after.total) : "—"}</td>
              <td className={`${cell} whitespace-nowrap font-semibold`}>{signed(r.difference)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <table className="mt-2 ml-auto border-collapse">
        <tbody>
          <tr>
            <th className="px-2 py-0.5 text-right font-normal">Було за рахунком{Number(c.before_total) !== Number(c.invoice_total) ? " (з попередніми коригуваннями)" : ""}:</th>
            <td className="px-2 py-0.5 text-right whitespace-nowrap">{money(c.before_total)} грн</td>
          </tr>
          <tr>
            <th className="px-2 py-0.5 text-right font-normal">Стало:</th>
            <td className="px-2 py-0.5 text-right whitespace-nowrap">{money(c.after_total)} грн</td>
          </tr>
          <tr>
            <th className="px-2 py-0.5 text-right font-semibold">{diff > 0 ? "До доплати замовником:" : "До повернення замовнику:"}</th>
            <td className="px-2 py-0.5 text-right font-semibold whitespace-nowrap">{money(Math.abs(diff))} грн</td>
          </tr>
          <tr>
            <th className="px-2 py-0.5 text-right font-normal">{c.vat_payer ? "У тому числі ПДВ 20 %:" : "ПДВ:"}</th>
            <td className="px-2 py-0.5 text-right whitespace-nowrap">{c.vat_payer ? `${signed(c.vat)} грн` : "без ПДВ"}</td>
          </tr>
        </tbody>
      </table>
      <p className="mt-3">
        {diff > 0 ? "Сума до доплати" : "Сума до повернення"}: <span className="font-semibold">{c.difference_in_words}</span>
        {c.vat_payer ? `, у тому числі ПДВ: ${c.vat_in_words.charAt(0).toLowerCase()}${c.vat_in_words.slice(1)}.` : ", без ПДВ."}
      </p>
      <p className="mt-2 text-[11px] text-neutral-700">
        Виставлений рахунок № {c.invoice_number} не змінюється: його номер, дата й сума зафіксовані при виставленні.
        Реквізити сторін — на день коригування. Коригування податкових документів (податкової накладної, розрахунку
        коригування) сторони оформлюють самостійно у своїй обліковій системі.
        {!c.issuer_is_platform && " Договір перевезення укладено напряму між замовником і перевізником; платформа «Шлях» не є експедитором."}
      </p>

      <div className="mt-10 grid grid-cols-2 gap-x-10">
        <div>
          <div className="font-semibold">Виконавець</div>
          <div>{c.issuer.name || "—"}</div>
          <div className="mt-6 border-b border-black" />
          <div className="mt-0.5 text-[10px] text-neutral-600">підпис / КЕП — після підключення Вчасно ЕДО</div>
        </div>
        <div>
          <div className="font-semibold">Замовник</div>
          <div>{c.payer.name || "—"}</div>
          <div className="mt-6 border-b border-black" />
          <div className="mt-0.5 text-[10px] text-neutral-600">підпис / КЕП — після підключення Вчасно ЕДО</div>
        </div>
      </div>
    </DocSheet>
  );
}
