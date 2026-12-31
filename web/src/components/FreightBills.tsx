"use client";

import Link from "next/link";
import ExcelLink from "@/components/ExcelLink";
import { Badge, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum, fmtUah } from "@/lib/format";
import type { FreightBillList } from "@/lib/types";

/** Рахунки й акти на фрахт з вибраних ТТН — у «Фінансах» обох сторін.
 *  Перевізник формує документ з доставлених ТТН одного замовника (одна ТТН = один рядок); замовник підписує акт
 *  або пише зауваження. Окремих рахунків на фрахт за кожен рейс більше немає. */
export default function FreightBills({ asCarrier }: { asCarrier: boolean }) {
  const { data, error, loading } = useApi<FreightBillList>("freight-bills");
  if (!data) return <Loading error={error} loading={loading} />;
  const bills = data.results;
  const showCreate = data.can_create; // компанія-перевізник (і замовник-перевізник теж)

  return (
    <section className="sheet p-0">
      <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2">
        <h2 className="text-[13px] font-semibold text-plum">Рахунки й акти на фрахт</h2>
        <span className="ml-auto" />
        {bills.length > 0 && <ExcelLink report="freight_bills" label="Рахунки й акти в Excel" />}
        {showCreate && (
          <Link className="btn" href="/cabinet/finance/freight-bills/new">Сформувати рахунок і акт</Link>
        )}
      </div>
      <p className="px-4 pb-2 text-[12px] text-quiet">
        {asCarrier
          ? "Виберіть доставлені ТТН одного замовника — сформуються рахунок на оплату й акт виконаних робіт: одна ТТН — один рядок. "
            + "Кожна ТТН може бути лише в одному документі. До підпису замовником документ можна анулювати — ТТН знову стануть доступні."
          : "Перевізник виставляє рахунок і акт за кількома ТТН. Перевірте ТТН, вагу й суми; акт підписує керівник або бухгалтер, "
            + "або напишіть зауваження — перевізник отримає сповіщення."}
      </p>
      {bills.length ? (
        <div className="overflow-x-auto">
          <table className="list min-w-[900px]">
            <thead>
              <tr>
                <th>Рахунок / акт</th>
                <th>Контрагент</th>
                <th>Рейси</th>
                <th className="num">ТТН</th>
                <th className="num">Тонн</th>
                <th className="num">Разом</th>
                <th>Стан</th>
              </tr>
            </thead>
            <tbody>
              {bills.map((b) => (
                <tr key={b.id} className={b.state === "cancelled" ? "opacity-60" : undefined}>
                  <td className="whitespace-nowrap">
                    <Link href={`/cabinet/finance/freight-bills/${b.id}`}>№ {b.invoice_number} / {b.act_number}</Link>
                    <div className="text-[11px] text-quiet">від {fmtDate(b.date)}</div>
                  </td>
                  <td>
                    {b.side === "carrier" ? b.customer.name : b.carrier.name}
                    <div className="text-[11px] text-quiet">{b.side === "carrier" ? "замовник — виставлено вами" : "перевізник — виставлено вам"}</div>
                  </td>
                  <td className="whitespace-nowrap text-[12px]">
                    {fmtDate(b.period_from, false)}{b.period_to !== b.period_from && ` — ${fmtDate(b.period_to, false)}`}
                  </td>
                  <td className="num">{b.trips_count}</td>
                  <td className="num">{fmtNum(b.tonnes, 3)}</td>
                  <td className="num whitespace-nowrap">
                    {fmtUah(b.total)}
                    {b.vat_payer && <div className="text-[11px] text-quiet">ПДВ {fmtUah(b.vat)}</div>}
                  </td>
                  <td className="whitespace-nowrap">
                    <Badge code={b.state}>{b.state_display}</Badge>
                    {b.state === "objected" && <div className="max-w-56 truncate text-[11px] text-quiet" title={b.objection}>{b.objection}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>
          {asCarrier
            ? "Документів ще немає. Натисніть «Сформувати рахунок і акт» і виберіть доставлені ТТН."
            : "Тут з’являться рахунки й акти, які виставлять перевізники."}
        </Empty>
      )}
    </section>
  );
}
