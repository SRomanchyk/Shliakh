"use client";

import Link from "next/link";
import { useApi } from "@/lib/api";
import { fmtDate, fmtUah } from "@/lib/format";
import type { TripCorrections, TripInvoices as TripInvoicesData } from "@/lib/types";

/** Рахунки рейсу: на фрахт (перевізник → замовник) і на послуги платформи (платформа → замовник).
 *  Видно лише виставнику й платнику; виставляються, щойно рейс доставлено.
 *  Коригування (хвиля 6): рахунок не переписується — різниця окремими документами під рахунком. */
export default function TripInvoices({ tripId }: { tripId: number }) {
  const { data } = useApi<TripInvoicesData>(`trips/${tripId}/invoices`);
  const { data: corr } = useApi<TripCorrections>(`trips/${tripId}/corrections`);
  if (!data || data.kinds.length === 0) return null;
  const items = corr?.items ?? [];
  const fin = corr?.finance;
  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Рахунки</h2>
      {data.invoices.length ? (
        <ul className="flex flex-col gap-1.5">
          {data.invoices.map((i) => (
            <li key={i.id}>
              <div className="flex flex-wrap items-baseline gap-x-2">
                <Link href={`/cabinet/trips/${tripId}/invoice/${i.kind}`}>
                  {i.kind === "freight" ? "На фрахт" : "На послуги платформи"} № {i.number}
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
        <p className="text-[12px] text-quiet">Рахунки виставляться автоматично, щойно рейс буде доставлено: сума — за вагою на вивантаженні.</p>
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
