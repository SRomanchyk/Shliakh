"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import DocSheet, { DocTable } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum } from "@/lib/format";
import type { InvoiceDoc, InvoiceParty } from "@/lib/types";

const nf2 = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
/** У рахунку суми завжди з копійками: «48 808,50». */
const money = (v: number) => nf2.format(v);

function Party({ p, missing }: { p: InvoiceParty; missing: string }) {
  return (
    <>
      <div className="font-semibold">{p.name || "—"}</div>
      <div>код ЄДРПОУ / РНОКПП {p.code || "—"}{p.vat_number && `, ІПН ${p.vat_number}`}</div>
      <div>{p.address || "—"}</div>
      <div>р/р {p.iban || "—"}{p.bank && `, ${p.bank}`}</div>
      <div>{p.vat_payer ? "платник ПДВ" : "не є платником ПДВ"}</div>
      {!p.configured && <div className="font-semibold text-red-700 print:text-black">{missing}</div>}
    </>
  );
}

/** Рахунок на оплату за рейсом: на фрахт (від перевізника) або на послуги платформи. */
export default function InvoiceDocView() {
  const { id, kind } = useParams<{ id: string; kind: string }>();
  const { data: inv, error, loading } = useApi<InvoiceDoc>(`trips/${id}/invoices/${kind}`);
  if (!inv) return <Loading error={error} loading={loading} />;
  const back = { href: `/cabinet/trips/${inv.trip.id}`, label: `рейс ${inv.trip.ttn_number}` };
  const issuerRole = inv.issuer_is_platform ? "Платформа (виконавець)" : "Перевізник (виконавець)";

  return (
    <DocSheet back={back}>
      <div className="flex items-start justify-between text-[10px] text-neutral-600">
        <div>Сформовано на платформі «Шлях»<br />за рейсом ТТН № {inv.trip.ttn_number}, замовлення №{inv.trip.order_number}</div>
        <div className="text-right">Номер, дата й сума<br />зафіксовані при виставленні</div>
      </div>
      <h1 className="mt-4 text-center text-[16px] font-bold">РАХУНОК НА ОПЛАТУ № {inv.number}</h1>
      <p className="mb-1 text-center">від {fmtDate(inv.date)}</p>
      <p className="mb-4 text-center text-[11px] text-neutral-700">
        {inv.issuer_is_platform ? "Послуги платформи з організації угоди" : "Оплата послуг з перевезення вантажу"}
      </p>

      <DocTable rows={[
        [issuerRole, <Party key="i" p={inv.issuer} missing={inv.issuer_is_platform
          ? "Реквізити платформи не налаштовано: оплату за цим рахунком не проводьте, зверніться до оператора."
          : "Перевізник не заповнив банківські реквізити (IBAN, банк) у профілі компанії."} />],
        ["Замовник (платник)", <Party key="p" p={inv.payer} missing="Платник не заповнив банківські реквізити." />],
        ["Підстава", inv.contract_number ? `Договір-заявка № ${inv.contract_number}` : "Договір перевезення на платформі «Шлях»"],
      ]} />

      <table className="mt-5 w-full border-collapse text-center">
        <thead>
          <tr className="bg-neutral-50">
            {["№", "Найменування", "Од.", "Кількість", `Ціна${inv.vat_payer ? " з ПДВ" : ""}, грн`, `Сума${inv.vat_payer ? " з ПДВ" : ""}, грн`].map((h) => (
              <th key={h} className="border border-neutral-400 px-1 py-1 font-semibold">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {/* Рядки: послуга і, якщо є, простій понад норму (рахунок на фрахт) */}
          {inv.lines.map((l, i) => (
            <tr key={i}>
              <td className="border border-neutral-400 px-1 py-1">{i + 1}</td>
              <td className="border border-neutral-400 px-1 py-1 text-left">{l.description}</td>
              <td className="border border-neutral-400 px-1 py-1">{l.unit}</td>
              <td className="border border-neutral-400 px-1 py-1">{fmtNum(l.quantity, 3)}</td>
              <td className="border border-neutral-400 px-1 py-1 whitespace-nowrap">{money(l.price)}</td>
              <td className="border border-neutral-400 px-1 py-1 whitespace-nowrap">{money(l.total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <table className="mt-2 ml-auto border-collapse">
        <tbody>
          <tr>
            <th className="px-2 py-0.5 text-right font-semibold">Разом до сплати:</th>
            <td className="px-2 py-0.5 text-right font-semibold whitespace-nowrap">{money(inv.total)} грн</td>
          </tr>
          <tr>
            <th className="px-2 py-0.5 text-right font-normal">{inv.vat_payer ? "У тому числі ПДВ 20 %:" : "ПДВ:"}</th>
            <td className="px-2 py-0.5 text-right whitespace-nowrap">{inv.vat_payer ? `${money(inv.vat)} грн` : "без ПДВ"}</td>
          </tr>
        </tbody>
      </table>
      <p className="mt-3">
        Всього до сплати: <span className="font-semibold">{inv.total_in_words}</span>
        {inv.vat_payer ? `, у тому числі ПДВ: ${inv.vat_in_words.charAt(0).toLowerCase()}${inv.vat_in_words.slice(1)}.` : ", без ПДВ."}
      </p>
      {inv.issuer_is_platform ? (
        <p className="mt-2 text-[11px] text-neutral-700">
          Плату платформи сплачує замовник понад фрахт; перевізник отримує фрахт повністю.
        </p>
      ) : (
        <p className="mt-2 text-[11px] text-neutral-700">
          Сума — за фактичною вагою на вивантаженні (талон зважування).
          {(inv.idle_total == null ? inv.lines.length > 1 : Number(inv.idle_total) > 0) && " Простій понад норму — за умовами договору-заявки й часом прибуття та виїзду з ТТН; у резерв оплати не входить, плата платформи на нього не нараховується."}
          {/* переадресація: доплата */}
          {Number(inv.redirect_total ?? 0) > 0 && " Доплата за зміну маршруту й простій на попередній точці — за додатковою угодою до договору-заявки; плата платформи на них не нараховується."}
          {" "}Договір перевезення укладено напряму між
          замовником і перевізником; платформа «Шлях» не є експедитором.
        </p>
      )}

      {/* коригування рахунків (хвиля 6): рахунок не змінюється, різниця — коригувальними документами */}
      {inv.corrections && inv.corrections.length > 0 && (
        <div className="mt-3 border border-amber-300 bg-amber-50 px-2 py-1.5 text-[11px] print:border-neutral-400 print:bg-white">
          <div className="font-semibold">До рахунку сформовано коригування (сума рахунку не змінюється):</div>
          <ul>
            {inv.corrections.map((c) => (
              <li key={c.id}>
                <Link href={`/cabinet/trips/${inv.trip.id}/correction/${c.id}`}>№ {c.number} від {fmtDate(c.date)}</Link>
                {" "}— {c.reason_display.toLowerCase()}: {Number(c.difference) > 0 ? "до доплати" : "до повернення"} {money(Math.abs(Number(c.difference)))} грн
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mt-10 grid grid-cols-2 gap-x-10">
        <div>
          <div className="font-semibold">Виписав (виконавець)</div>
          <div>{inv.issuer.name || "—"}</div>
          <div className="mt-6 border-b border-black" />
          <div className="mt-0.5 text-[10px] text-neutral-600">підпис / КЕП — після підключення Вчасно ЕДО</div>
        </div>
      </div>
    </DocSheet>
  );
}
