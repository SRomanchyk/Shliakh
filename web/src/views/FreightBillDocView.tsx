"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum } from "@/lib/format";
import { CanDo } from "@/lib/session";
import type { FreightBillDoc, FreightBillLine } from "@/lib/types";
import { useAction } from "@/lib/useAction";
import { ActParty } from "./PlatformActDocView";

const nf2 = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (v: number | string) => nf2.format(Number(v));
const cell = "border border-neutral-400 px-1 py-1";
const CARRIER_MISSING = "У перевізника не вказано IBAN чи банк: оплату за цим рахунком не проводьте, доки реквізити не внесуть.";

/** Рядки рахунку за ТТН: фрахт, простій на завантаженні й вивантаженні, доплати за зміну маршруту, акти коригування простою. */
export function invoiceRows(l: FreightBillLine) {
  const rows: { description: string; unit: string; quantity: number | string; price: number | string; total: number | string }[] = [
    { description: l.description, unit: l.unit, quantity: l.quantity, price: l.price, total: l.freight },
  ];
  if (Number(l.idle_loading.total)) {
    rows.push({ description: `Простій понад норму на завантаженні, ТТН № ${l.ttn_number}`, unit: "год", ...l.idle_loading, quantity: l.idle_loading.hours });
  }
  if (Number(l.idle_unloading.total)) {
    rows.push({ description: `Простій понад норму на вивантаженні, ТТН № ${l.ttn_number}`, unit: "год", ...l.idle_unloading, quantity: l.idle_unloading.hours });
  }
  for (const x of [...l.redirect_lines, ...l.adjust_lines]) rows.push(x);
  return rows;
}

function Header({ bill, title }: { bill: FreightBillDoc; title: string }) {
  return (
    <>
      <div className="flex items-start justify-between text-[10px] text-neutral-600">
        <div>Сформовано на платформі «Шлях»<br />з {bill.trips_count} ТТН, рейси {fmtDate(bill.period_from)} — {fmtDate(bill.period_to)}</div>
        <div className="text-right">
          {bill.state === "cancelled" ? <b className="text-red-700 print:text-black">АНУЛЬОВАНО {fmtDate(bill.cancelled_at)}</b>
            : <>Номер, дата, суми й реквізити<br />зафіксовані при формуванні</>}
        </div>
      </div>
      <h1 className="mt-4 text-center text-[16px] font-bold">{title}</h1>
      <p className="mb-4 text-center">від {fmtDate(bill.date)}</p>
    </>
  );
}

function Totals({ bill, label }: { bill: FreightBillDoc; label: string }) {
  return (
    <>
      <table className="mt-2 ml-auto border-collapse">
        <tbody>
          <tr><th className="px-2 py-0.5 text-right font-normal">ТТН: {bill.trips_count}, тонн:</th><td className="px-2 py-0.5 text-right">{fmtNum(bill.tonnes, 3)}</td></tr>
          <tr><th className="px-2 py-0.5 text-right font-semibold">{label}:</th><td className="px-2 py-0.5 text-right font-semibold whitespace-nowrap">{money(bill.total)} грн</td></tr>
          <tr>
            <th className="px-2 py-0.5 text-right font-normal">{bill.vat_payer ? "У тому числі ПДВ 20 %:" : "ПДВ:"}</th>
            <td className="px-2 py-0.5 text-right whitespace-nowrap">{bill.vat_payer ? `${money(bill.vat)} грн` : "без ПДВ"}</td>
          </tr>
        </tbody>
      </table>
      <p className="mt-3">
        {label}: <span className="font-semibold">{bill.total_in_words}</span>
        {bill.vat_payer ? `, у тому числі ПДВ: ${bill.vat_in_words.charAt(0).toLowerCase()}${bill.vat_in_words.slice(1)}.` : ", без ПДВ."}
      </p>
    </>
  );
}

/** Дії над документом і стан: замовник підписує акт або пише зауваження; перевізник анулює до підпису. */
function Actions({ bill, reload, other }: { bill: FreightBillDoc; reload: () => void; other: { href: string; label: string } }) {
  const action = useAction(reload);
  const [mode, setMode] = useState<"" | "object" | "cancel">("");
  const [text, setText] = useState("");
  return (
    <div className="mx-auto mt-3 max-w-[210mm] space-y-2 px-3 print:hidden">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <span>Стан: <b>{bill.state_display}</b>{bill.signed_at && `, ${new Date(bill.signed_at).toLocaleString("uk-UA")}`}</span>
        <Link className="ml-auto" href={other.href}>{other.label}</Link>
      </div>
      {bill.objection && <p className="text-[13px]">Зауваження замовника ({fmtDate(bill.objected_at)}): {bill.objection}</p>}
      {bill.state === "cancelled" && (
        <p className="text-[13px]">Анульовано перевізником{bill.cancel_reason && `: ${bill.cancel_reason}`}. ТТН цього документа знову можна включити в рахунок.</p>
      )}
      <div className="flex flex-wrap items-start gap-2">
        {bill.can_sign && (
          <CanDo hide>
            <button className="btn" disabled={action.busy} title="Імітація КЕП: справжній підпис — через Вчасно ЕДО"
              onClick={() => action.run(`freight-bills/${bill.id}/sign`)}>
              Підписати акт
            </button>
          </CanDo>
        )}
        {bill.can_sign && bill.state === "issued" && !mode && (
          <CanDo hide><button className="btn-secondary" onClick={() => setMode("object")}>Є зауваження</button></CanDo>
        )}
        {bill.can_cancel && !mode && (
          <CanDo hide><button className="btn-secondary" onClick={() => setMode("cancel")}>Анулювати</button></CanDo>
        )}
        {mode && (
          <form className="flex w-full flex-wrap gap-2" onSubmit={async (e) => {
            e.preventDefault();
            const ok = mode === "object"
              ? await action.run(`freight-bills/${bill.id}/object`, { text })
              : await action.run(`freight-bills/${bill.id}/cancel`, { reason: text });
            if (ok) { setMode(""); setText(""); }
          }}>
            <input className="field min-w-0 flex-1" value={text} onChange={(e) => setText(e.target.value)}
              aria-label={mode === "object" ? "Зауваження до акта" : "Причина анулювання"}
              placeholder={mode === "object" ? "Що не так: ТТН, вага, ставка, простій…" : "Причина (необов’язково): напр. виправлю вагу"} />
            <button className="btn" disabled={action.busy || (mode === "object" && text.trim().length < 5)}>
              {mode === "object" ? "Надіслати перевізнику" : "Анулювати документ"}
            </button>
            <button type="button" className="btn-secondary" onClick={() => setMode("")}>Скасувати</button>
          </form>
        )}
      </div>
      {action.error && <p role="alert" className="text-red-700">{action.error}</p>}
    </div>
  );
}

function Corrections({ bill }: { bill: FreightBillDoc }) {
  if (!bill.corrections.length) return null;
  return (
    <div className="mx-auto mt-3 max-w-[210mm] px-3 text-[13px] print:hidden">
      <b>Коригування до документа:</b>{" "}
      {bill.corrections.map((c, i) => (
        <span key={c.id}>
          {i > 0 && ", "}
          <Link href={`/cabinet/trips/${c.trip_id}/correction/${c.id}`}>№ {c.number}</Link> (ТТН {c.ttn_number},{" "}
          {Number(c.difference) > 0 ? "+" : "−"}{money(Math.abs(Number(c.difference)))} грн)
        </span>
      ))}
    </div>
  );
}

function useBill() {
  const { id } = useParams<{ id: string }>();
  return useApi<FreightBillDoc>(`freight-bills/${id}`);
}

/** Акт виконаних робіт (надання послуг з перевезення) за вибраними ТТН: одна ТТН — один рядок. */
export default function FreightBillDocView() {
  const { data: bill, error, loading, reload } = useBill();
  if (!bill) return <Loading error={error} loading={loading} />;
  const back = { href: "/cabinet/finance", label: "Фінанси" };
  const withVat = bill.vat_payer ? " з ПДВ" : "";

  return (
    <>
      <Actions bill={bill} reload={reload} other={{ href: `/cabinet/finance/freight-bills/${bill.id}/invoice`, label: `Рахунок № ${bill.invoice_number}` }} />
      <Corrections bill={bill} />
      <DocSheet back={back}>
        <Header bill={bill} title={`АКТ ВИКОНАНИХ РОБІТ (НАДАННЯ ПОСЛУГ) № ${bill.act_number}`} />
        <DocTable rows={[
          ["Виконавець (перевізник)", <ActParty key="i" p={bill.issuer} missing={CARRIER_MISSING} />],
          ["Замовник", <ActParty key="p" p={bill.payer} />],
          ["Послуга", "Послуги з перевезення вантажів автомобільним транспортом за договорами-заявками на платформі «Шлях»"],
          ["Рахунок", `№ ${bill.invoice_number} від ${fmtDate(bill.date)}`],
        ]} />

        <table className="mt-5 w-full border-collapse text-center text-[11px]">
          <thead>
            <tr className="bg-neutral-50">
              {["№", "ТТН, дата", "Договір-заявка", "Маршрут, вантаж", "Вага, т", "Ставка, грн", `Фрахт${withVat}`, `Простій${withVat}`,
                `Доплати, коригування${withVat}`, `Сума${withVat}, грн`].map((h) => (
                <th key={h} className={`${cell} font-semibold`}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {bill.lines.map((l) => (
              <tr key={l.position}>
                <td className={cell}>{l.position}</td>
                <td className={`${cell} whitespace-nowrap`}>
                  <Link href={`/cabinet/trips/${l.trip_id}`} className="print:text-black print:no-underline">{l.ttn_number}</Link>
                  <div>{fmtDate(l.trip_date)}</div>
                </td>
                <td className={cell}>{l.contract_number || "—"}</td>
                <td className={`${cell} text-left`}>{l.route}<div className="text-neutral-600">{l.cargo}</div></td>
                <td className={cell}>{l.weight_t == null ? "—" : fmtNum(l.weight_t, 3)}</td>
                <td className={`${cell} whitespace-nowrap`}>{money(l.price)}{l.unit === "т" ? "/т" : " за рейс"}</td>
                <td className={`${cell} whitespace-nowrap`}>{money(l.freight)}</td>
                <td className={`${cell} whitespace-nowrap`}>{Number(l.idle_total) ? money(l.idle_total) : "—"}</td>
                <td className={`${cell} whitespace-nowrap`}>
                  {Number(l.redirect_total) + Number(l.adjust_total) ? money(Number(l.redirect_total) + Number(l.adjust_total)) : "—"}
                </td>
                <td className={`${cell} whitespace-nowrap font-semibold`}>{money(l.total)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <Totals bill={bill} label="Загальна вартість послуг" />
        <p className="mt-2 text-[11px] text-neutral-700">
          Послуги з перевезення за переліченими ТТН надано в повному обсязі; вага — за якою рахується фрахт згідно з
          договором-заявкою. Простій понад норму, доплати за зміну маршруту й підписані акти коригування простою — окремими
          колонками. Зміни після підписання оформлюються коригуванням до цього рахунку й акта.
        </p>
        <Signatures parties={[
          { role: "Виконавець", name: bill.issuer.name || bill.carrier.name, signedAt: true },
          { role: "Замовник", name: bill.payer.name + (bill.signed_by ? ` (${bill.signed_by})` : ""), signedAt: bill.signed_at },
        ]} />
      </DocSheet>
    </>
  );
}

/** Рахунок на оплату за тими самими ТТН. */
export function FreightBillInvoiceView() {
  const { data: bill, error, loading, reload } = useBill();
  if (!bill) return <Loading error={error} loading={loading} />;
  const back = { href: `/cabinet/finance/freight-bills/${bill.id}`, label: `акт № ${bill.act_number}` };
  const withVat = bill.vat_payer ? " з ПДВ" : "";
  let n = 0;

  return (
    <>
      <Actions bill={bill} reload={reload} other={{ href: `/cabinet/finance/freight-bills/${bill.id}`, label: `Акт № ${bill.act_number}` }} />
      <DocSheet back={back}>
        <Header bill={bill} title={`РАХУНОК НА ОПЛАТУ № ${bill.invoice_number}`} />
        <DocTable rows={[
          ["Перевізник (постачальник)", <ActParty key="i" p={bill.issuer} missing={CARRIER_MISSING} />],
          ["Замовник (платник)", <ActParty key="p" p={bill.payer} />],
          ["Підстава", `Акт виконаних робіт № ${bill.act_number} від ${fmtDate(bill.date)}; договори-заявки на платформі «Шлях»`],
        ]} />
        <table className="mt-5 w-full border-collapse text-center text-[11px]">
          <thead>
            <tr className="bg-neutral-50">
              {["№", "Найменування", "Од.", "К-сть", `Ціна${withVat}, грн`, `Сума${withVat}, грн`].map((h) => (
                <th key={h} className={`${cell} font-semibold`}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {bill.lines.flatMap((l) => invoiceRows(l).map((r, i) => (
              <tr key={`${l.position}-${i}`}>
                <td className={cell}>{++n}</td>
                <td className={`${cell} text-left`}>{r.description}</td>
                <td className={cell}>{r.unit}</td>
                <td className={cell}>{fmtNum(Number(r.quantity), r.unit === "т" ? 3 : 2)}</td>
                <td className={`${cell} whitespace-nowrap`}>{money(r.price)}</td>
                <td className={`${cell} whitespace-nowrap`}>{money(r.total)}</td>
              </tr>
            )))}
          </tbody>
        </table>
        <Totals bill={bill} label="Всього до сплати" />
        <p className="mt-2 text-[11px] text-neutral-700">
          Оплата — на рахунок перевізника, зазначений вище. Резерв оплати на платформі (якщо його зроблено) виплачується
          перевізнику після підписання акта приймання одержувачем; цей рахунок — документ для бухгалтерського обліку сторін.
        </p>
      </DocSheet>
    </>
  );
}
