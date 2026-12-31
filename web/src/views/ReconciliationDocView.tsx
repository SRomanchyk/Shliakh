"use client";

import Link from "next/link";
import { useMemo, useSyncExternalStore } from "react";
import DocSheet from "@/components/DocSheet";
import ExcelLink from "@/components/ExcelLink";
import { Loading } from "@/components/ui";
import { useApi, withParams } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { Reconciliation } from "@/lib/types";

const nf2 = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (v: number | null | undefined) => (v ? nf2.format(v) : "");
const debitOf = (saldo: number) => (saldo > 0 ? saldo : 0);
const creditOf = (saldo: number) => (saldo < 0 ? -saldo : 0);

const cell = "border border-neutral-400 px-1 py-1";
const noSubscribe = () => () => {};

/** Акт звірки взаєморозрахунків за період. Адреса: /cabinet/finance/reconciliation?counterparty=<id>|platform&date_from&date_to.
 *  Ліворуч — дані моєї компанії, праворуч — дані контрагента (дзеркально; дані з платформи, тож збігаються). */
export default function ReconciliationDocView() {
  // параметри адреси: на сервері їх немає (null), у браузері — з window.location
  const search = useSyncExternalStore(noSubscribe, () => window.location.search, () => null);
  const params = useMemo(() => {
    if (search === null) return null;
    const q = new URLSearchParams(search);
    return { counterparty: q.get("counterparty") ?? "", date_from: q.get("date_from") ?? "", date_to: q.get("date_to") ?? "" };
  }, [search]);
  const { data: r, error, loading } = useApi<Reconciliation>(params ? withParams("reconciliation", params) : null);
  if (!r || !params) return <Loading error={error} loading={loading || !params} />;
  const back = r.with_platform || !/^\d+$/.test(params.counterparty)
    ? { href: "/cabinet/finance", label: "Фінанси" }
    : { href: `/cabinet/counterparties/${params.counterparty}`, label: r.counterparty.name };
  const me = r.company.name;
  const other = r.counterparty.name;
  const m = r.mirror;

  return (
    <>
      <div className="mx-auto mt-3 flex max-w-[210mm] justify-end px-3 print:hidden">
        <ExcelLink report="reconciliation" params={params} />
      </div>
      <DocSheet back={back}>
        <h1 className="text-center text-[16px] font-bold">АКТ ЗВІРКИ ВЗАЄМОРОЗРАХУНКІВ</h1>
        <p className="mb-1 text-center">за період з {fmtDate(r.date_from)} по {fmtDate(r.date_to)}</p>
        <p className="mb-4 text-center text-[11px]">
          між {me} (код {r.company.code}) та {other}{r.counterparty.code && ` (код ${r.counterparty.code})`}
          {r.with_platform && " — послуги платформи"}
        </p>

        <table className="w-full border-collapse text-center text-[11px]">
          <thead>
            <tr className="bg-neutral-50">
              <th className={cell} colSpan={4}>За даними {me}, грн</th>
              <th className={cell} colSpan={2}>За даними {other}, грн</th>
            </tr>
            <tr className="bg-neutral-50">
              <th className={cell}>Дата</th>
              <th className={cell}>Документ</th>
              <th className={cell}>Дебет</th>
              <th className={cell}>Кредит</th>
              <th className={cell}>Дебет</th>
              <th className={cell}>Кредит</th>
            </tr>
          </thead>
          <tbody>
            <tr className="font-semibold">
              <td className={cell} colSpan={2}>Сальдо на {fmtDate(r.date_from)}</td>
              <td className={cell}>{money(debitOf(r.opening))}</td>
              <td className={cell}>{money(creditOf(r.opening))}</td>
              <td className={cell}>{money(debitOf(m.opening))}</td>
              <td className={cell}>{money(creditOf(m.opening))}</td>
            </tr>
            {r.rows.map((row, i) => (
              <tr key={i}>
                <td className={`${cell} whitespace-nowrap`}>{fmtDate(row.date)}</td>
                <td className={`${cell} text-left`}>
                  {row.trip_id ? <Link href={`/cabinet/trips/${row.trip_id}`} className="print:text-black print:no-underline">{row.document}</Link> : row.document}
                </td>
                <td className={cell}>{money(row.debit)}</td>
                <td className={cell}>{money(row.credit)}</td>
                <td className={cell}>{money(row.credit)}</td>
                <td className={cell}>{money(row.debit)}</td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className={cell} colSpan={2}>Обороти за період</td>
              <td className={cell}>{money(r.debit)}</td>
              <td className={cell}>{money(r.credit)}</td>
              <td className={cell}>{money(m.debit)}</td>
              <td className={cell}>{money(m.credit)}</td>
            </tr>
            <tr className="font-semibold">
              <td className={cell} colSpan={2}>Сальдо на {fmtDate(r.date_to)}</td>
              <td className={cell}>{money(debitOf(r.closing))}</td>
              <td className={cell}>{money(creditOf(r.closing))}</td>
              <td className={cell}>{money(debitOf(m.closing))}</td>
              <td className={cell}>{money(creditOf(m.closing))}</td>
            </tr>
          </tbody>
        </table>
        <p className="mt-3 font-semibold">За даними {me} на {fmtDate(r.date_to)}: {r.closing_text}</p>
        {r.reserved.length > 0 && (
          <div className="mt-3 text-[11px]">
            <div className="font-semibold">Довідково: у резерві, ще не виплачено (сальдо не змінює)</div>
            <ul className="list-disc pl-5">
              {r.reserved.map((x) => (
                <li key={x.trip_id}>
                  ТТН {x.ttn_number}: {nf2.format(x.amount)} грн з {fmtDate(x.date)}
                  {Number(x.frozen) > 0 && `, заморожено спором ${nf2.format(x.frozen)} грн`}
                </li>
              ))}
            </ul>
          </div>
        )}
        <p className="mt-2 text-[10px] text-neutral-600">
          Сформовано з даних платформи «Шлях»: рахунки, виставлені на платформі, і оплати з резерву. Оплати поза платформою
          (напр. простій, сплачений напряму) у звірку не потрапляють.
        </p>
        <div className="mt-8 grid grid-cols-2 gap-x-10">
          {[me, other].map((name) => (
            <div key={name}>
              <div className="font-semibold">{name}</div>
              <div className="mt-6 border-b border-black" />
              <div className="mt-0.5 text-[10px] text-neutral-600">підпис / КЕП</div>
            </div>
          ))}
        </div>
      </DocSheet>
    </>
  );
}
