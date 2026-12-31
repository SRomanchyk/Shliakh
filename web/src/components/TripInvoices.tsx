"use client";

import Link from "next/link";
import { useApi } from "@/lib/api";
import { fmtDate, fmtUah } from "@/lib/format";
import type { TripCorrections, TripInvoices as TripInvoicesData } from "@/lib/types";

/** Рахунки рейсу: на фрахт (перевізник → замовник) і на послуги платформи (платформа → замовник).
 *  Видно лише виставнику й платнику. Рахунок на послуги платформи виставляється сам, щойно рейс доставлено;
 *  рахунок і акт на фрахт перевізник формує з вибраних ТТН у «Фінансах» — тут посилання, куди увійшла ця ТТН.
 *  Старі рахунки на фрахт за рейс показуються як були.
 *  Коригування (хвиля 6): рахунок не переписується — різниця окремими документами під рахунком. */
export default function TripInvoices({ tripId }: { tripId: number }) {
  const { data } = useApi<TripInvoicesData>(`trips/${tripId}/invoices`);
  const { data: corr } = useApi<TripCorrections>(`trips/${tripId}/corrections`);
  if (!data || data.kinds.length === 0) return null;
  const items = corr?.items ?? [];
  const fin = corr?.finance;
  const bill = data.freight_bill;
  const billCorrections = bill ? items.filter((c) => c.freight_bill_id === bill.id) : [];
  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Рахунки</h2>
      {data.kinds.includes("freight") && (
        <div className="mb-1.5">
          {bill ? (
            <>
              <div className="flex flex-wrap items-baseline gap-x-2">
                <Link href={`/cabinet/finance/freight-bills/${bill.id}/invoice`}>Рахунок на фрахт № {bill.invoice_number}</Link>
                <span>і</span>
                <Link href={`/cabinet/finance/freight-bills/${bill.id}`}>акт № {bill.act_number}</Link>
                <span className="text-[12px] text-quiet">від {fmtDate(bill.date)} · {bill.state_display.toLowerCase()}</span>
              </div>
              {billCorrections.map((c) => (
                <div key={c.id} className="ml-4 flex flex-wrap items-baseline gap-x-2 text-[12px]">
                  <Link href={`/cabinet/trips/${tripId}/correction/${c.id}`}>Коригування № {c.number}</Link>
                  <span className="text-quiet">від {fmtDate(c.date)} · {c.reason_display.toLowerCase()}</span>
                  <span className={`ml-auto whitespace-nowrap ${Number(c.difference) < 0 ? "text-emerald-800" : "text-red-800"}`}>
                    {Number(c.difference) > 0 ? "+" : "−"}{fmtUah(Math.abs(Number(c.difference)))}
                  </span>
                </div>
              ))}
            </>
          ) : !data.invoices.some((i) => i.kind === "freight") && (
            <p className="text-[12px] text-quiet">
              На фрахт: ТТН ще не в рахунку й акті.{" "}
              {data.freight_blocked === "" ? (
                <Link href="/cabinet/finance/freight-bills/new">Сформувати рахунок і акт</Link>
              ) : data.freight_blocked ? (
                <>Включити поки не можна: {data.freight_blocked.charAt(0).toLowerCase()}{data.freight_blocked.slice(1)}</>
              ) : (
                "Рахунок і акт перевізник формує з кількох доставлених ТТН."
              )}
            </p>
          )}
        </div>
      )}
      {data.invoices.length ? (
        <ul className="flex flex-col gap-1.5">
          {data.invoices.map((i) => (
            <li key={i.id}>
              <div className="flex flex-wrap items-baseline gap-x-2">
                <Link href={`/cabinet/trips/${tripId}/invoice/${i.kind}`}>
                  {i.kind === "freight" ? "На фрахт (за рейс, до 31.12.2026)" : "На послуги платформи"} № {i.number}
                </Link>
                <span className="text-[12px] text-quiet">від {fmtDate(i.date)} · {i.issuer}</span>
                <span className="ml-auto whitespace-nowrap font-semibold">{fmtUah(i.total)}</span>
              </div>
              {/* коригування рахунків (хвиля 6) */}
              {items.filter((c) => c.invoice_id === i.id).map((c) => (
                <div key={c.id} className="ml-4 flex flex-wrap items-baseline gap-x-2 text-[12px]">
                  <Link href={`/cabinet/trips/${tripId}/correction/${c.id}`}>Коригування № {c.number}</Link>
                  <span className="text-quiet">від {fmtDate(c.date)} · {c.reason_display.toLowerCase()}</span>
                  <span className={`ml-auto whitespace-nowrap ${Number(c.difference) < 0 ? "text-emerald-800" : "text-red-800"}`}>
                    {Number(c.difference) > 0 ? "+" : "−"}{fmtUah(Math.abs(Number(c.difference)))}
                  </span>
                </div>
              ))}
            </li>
          ))}
        </ul>
      ) : (
        data.kinds.includes("commission") && (
          <p className="text-[12px] text-quiet">Рахунок на послуги платформи виставиться автоматично, щойно рейс буде доставлено: сума — за вагою на вивантаженні.</p>
        )
      )}
      {fin && Number(fin.total) !== 0 && (
        <p className="mt-2 border-t border-line pt-2 text-[12px]">
          За коригуваннями {Number(fin.total) < 0
            ? <>до повернення замовнику <span className="font-semibold">{fmtUah(fin.refund)}</span></>
            : <>до доплати замовником <span className="font-semibold">{fmtUah(fin.topup)}</span></>}
          {fin.commission != null && Number(fin.commission) !== 0 && (
            <span className="text-quiet"> (фрахт {fmtUah(fin.freight)}, плата платформи {fmtUah(fin.commission)})</span>
          )}
          . <span className="text-quiet">Банк поки імітується: різниця показується, реального переказу немає.</span>
        </p>
      )}
    </section>
  );
}
