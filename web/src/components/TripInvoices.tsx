"use client";

import Link from "next/link";
import { useApi } from "@/lib/api";
import { fmtDate, fmtUah } from "@/lib/format";
import type { TripInvoices as TripInvoicesData } from "@/lib/types";

/** Рахунки рейсу: на фрахт (перевізник → замовник) і на послуги платформи (платформа → замовник).
 *  Видно лише виставнику й платнику; виставляються, щойно рейс доставлено. */
export default function TripInvoices({ tripId }: { tripId: number }) {
  const { data } = useApi<TripInvoicesData>(`trips/${tripId}/invoices`);
  if (!data || data.kinds.length === 0) return null;
  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Рахунки</h2>
      {data.invoices.length ? (
        <ul className="flex flex-col gap-1.5">
          {data.invoices.map((i) => (
            <li key={i.id} className="flex flex-wrap items-baseline gap-x-2">
              <Link href={`/cabinet/trips/${tripId}/invoice/${i.kind}`}>
                {i.kind === "freight" ? "На фрахт" : "На послуги платформи"} № {i.number}
              </Link>
              <span className="text-[12px] text-quiet">від {fmtDate(i.date)} · {i.issuer}</span>
              <span className="ml-auto whitespace-nowrap font-semibold">{fmtUah(i.total)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-[12px] text-quiet">Рахунки виставляться автоматично, щойно рейс буде доставлено: сума — за вагою на вивантаженні.</p>
      )}
    </section>
  );
}
