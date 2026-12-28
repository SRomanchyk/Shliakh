"use client";

import Link from "next/link";
import { useState } from "react";
import { fmtHours } from "@/components/IdleTime";
import { Badge, ControlPanel, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import { CanDo, useSession } from "@/lib/session";
import { useAction } from "@/lib/useAction";

type Row = {
  id: number;
  ttn_number: string;
  date: string;
  trip_status: string;
  trip_status_display: string;
  order: { id: number; number: number };
  partner: string;
  weight_t: number | null;
  final: boolean;
  rate: number;
  rate_suffix: string;
  freight: number;
  /** Простій понад норму: доплата понад резерв за рахунком на фрахт, без комісії. */
  idle: number;
  idle_hours: number;
  idle_final: boolean;
  status: "awaiting" | "reserved" | "paid" | "refund" | "dispute";
  status_display: string;
  reserved_at: string | null;
  paid_at: string | null;
  // лише замовнику
  commission?: number;
  percent?: number;
  total?: number;
  reserved_amount?: number | null;
  can_reserve?: boolean;
};
type Section = { rows: Row[]; totals: Record<string, number> };
type Finance = { commission_percent: number; customer: Section | null; carrier: Section | null };

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="sheet min-w-40 flex-1 p-3">
      <div className="text-[12px] text-quiet">{label}</div>
      <div className="text-[18px] font-semibold">{value}</div>
      {hint && <div className="text-[11px] text-quiet">{hint}</div>}
    </div>
  );
}

const FILTERS = { all: "Усі", awaiting: "Очікують резерву", reserved: "У резерві", paid: "Виплачено" } as const;

/** З-5 (замовник): фрахт, комісія, резерви. Р-4 (перевізник): виплати й резерв. */
export default function FinanceView() {
  const { company } = useSession();
  const { data, error, loading, reload } = useApi<Finance>("finance");
  const action = useAction(reload);
  const [filter, setFilter] = useState<keyof typeof FILTERS>("all");
  if (!data) return <Loading error={error} loading={loading} />;

  const asCustomer = company.is_customer && !!data.customer;
  const section = asCustomer ? data.customer : company.is_carrier ? data.carrier : null;
  const t = section?.totals ?? {};
  // «У резерві» показує й заморожені спором
  const rows = (section?.rows ?? []).filter(
    (r) => filter === "all" || r.status === filter || (filter === "reserved" && r.status === "dispute"),
  );
  const pct = fmtNum(data.commission_percent);

  return (
    <>
      <ControlPanel title={asCustomer ? "Фінанси" : "Виплати"}>
        <div className="flex flex-wrap gap-1" role="group" aria-label="Фільтр оплат">
          {Object.entries(FILTERS).map(([k, label]) => (
            <button key={k} className={filter === k ? "btn" : "btn-secondary"} onClick={() => setFilter(k as keyof typeof FILTERS)}>
              {label}
            </button>
          ))}
        </div>
        {/* Звіти CSV для бухгалтерії: фінанси (з тим самим фільтром оплати) і рахунки */}
        <a className="btn-secondary whitespace-nowrap" download
          href={`/api/reports/finance${filter === "all" ? "" : `?payment=${filter === "reserved" ? "reserved,dispute" : filter}`}`}>
          Вивантажити в Excel (CSV)
        </a>
        <a className="btn-secondary whitespace-nowrap" download href="/api/reports/invoices">Рахунки (CSV)</a>
      </ControlPanel>
      {action.error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-800">{action.error}</p>}

      <div className="space-y-3 p-3 sm:p-4">
        {asCustomer ? (
          <div className="flex flex-wrap gap-3">
            <Tile label="Потрібно зарезервувати" value={fmtUah(t.awaiting ?? 0)} hint="фрахт + комісія за планом" />
            <Tile label="У резерві" value={fmtUah(t.reserved ?? 0)} hint="виплатиться після приймання" />
            <Tile label="Виплачено перевізникам" value={fmtUah(t.paid ?? 0)} hint="разом із комісією" />
            <Tile label={`Комісія платформи ${pct} %`} value={fmtUah(t.commission ?? 0)} hint="у резерві й виплачених" />
            <Tile label="Простої понад норму" value={fmtUah(t.idle ?? 0)} hint="доплата понад резерв, без комісії" />
          </div>
        ) : (
          <div className="flex flex-wrap gap-3">
            <Tile label="Очікує резерву замовником" value={fmtUah(t.awaiting ?? 0)} />
            <Tile label="У резерві" value={fmtUah(t.reserved ?? 0)} hint="гроші гарантовано, виплата після приймання" />
            <Tile label="Виплачено" value={fmtUah(t.paid ?? 0)} hint="фрахт повністю, без утримань" />
            <Tile label="Простої понад норму" value={fmtUah(t.idle ?? 0)} hint="замовник доплачує за рахунком на фрахт" />
          </div>
        )}

        <p className="text-[12px] text-quiet">
          {asCustomer
            ? `Оплата кожного рейсу резервується до підтвердження доставки. Перевізник отримує фрахт після підпису акта одержувачем; комісія платформи — ${pct} % понад фрахт. `
            : "Замовник резервує оплату кожного рейсу заздалегідь; гроші надходять вам, щойно одержувач підпише акт приймання. "}
          Банк поки імітується: резерв — кнопкою, без реального переказу. Сума за тонну перераховується за вагою на вивантаженні.
          {" "}Простій понад норму в резерв не входить (резерв робиться до рейсу): {asCustomer ? "ви доплачуєте" : "замовник доплачує"} його
          окремим рядком у рахунку на фрахт, комісія платформи на простій не нараховується.
        </p>

        <div className="sheet overflow-x-auto">
          {rows.length ? (
            <table className="list min-w-[1000px]">
              <thead>
                <tr>
                  <th>ТТН</th>
                  <th>Дата</th>
                  <th>Замовлення</th>
                  <th>{asCustomer ? "Перевізник" : "Замовник"}</th>
                  <th>Рейс</th>
                  <th className="num">Вага, т</th>
                  <th className="num">Ставка</th>
                  <th className="num">Фрахт</th>
                  <th className="num">Простій</th>
                  {asCustomer && <th className="num">Комісія</th>}
                  {asCustomer && <th className="num">До сплати</th>}
                  <th>Оплата</th>
                  <th>Рахунки</th>
                  {asCustomer && <th></th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td><Link href={`/cabinet/trips/${r.id}`}>{r.ttn_number}</Link></td>
                    <td>{fmtDate(r.date, false)}</td>
                    <td><Link href={`/cabinet/orders/${r.order.id}`}>№{r.order.number}</Link></td>
                    <td>{r.partner}</td>
                    <td><Badge code={r.trip_status}>{r.trip_status_display}</Badge></td>
                    <td className="num whitespace-nowrap" title={r.final ? "фактична вага на вивантаженні" : "планова вага"}>
                      {r.weight_t == null ? "—" : fmtNum(r.weight_t, 3)}
                      {!r.final && <span className="text-quiet"> план</span>}
                    </td>
                    <td className="num whitespace-nowrap">{fmtNum(r.rate)} {r.rate_suffix}</td>
                    <td className="num whitespace-nowrap">{fmtUah(r.freight)}</td>
                    <td className="num whitespace-nowrap" title="понад норму; доплачується понад резерв">
                      {r.idle ? fmtUah(r.idle) : <span className="text-quiet">—</span>}
                      {r.idle > 0 && (
                        <div className="text-[11px] text-quiet">{fmtHours(r.idle_hours)}{!r.idle_final && ", ще не остаточно"}</div>
                      )}
                    </td>
                    {asCustomer && <td className="num whitespace-nowrap">{fmtUah(r.commission ?? 0)}</td>}
                    {asCustomer && (
                      <td className="num whitespace-nowrap font-semibold">
                        {fmtUah(r.total ?? 0)}
                        {r.reserved_amount != null && r.reserved_amount !== r.total && (
                          <div className="text-[11px] font-normal text-quiet">резерв {fmtUah(r.reserved_amount)}</div>
                        )}
                      </td>
                    )}
                    <td className="whitespace-nowrap">
                      <Badge code={r.status}>{r.status_display}</Badge>
                      {(r.paid_at || r.reserved_at) && (
                        <div className="text-[11px] text-quiet">{fmtDateTime(r.paid_at ?? r.reserved_at)}</div>
                      )}
                    </td>
                    <td className="whitespace-nowrap">
                      {/* Рахунки виставляються, щойно рейс доставлено (сума — за вагою на вивантаженні) */}
                      {r.trip_status === "delivered" ? (
                        <span className="flex flex-col text-[12px]">
                          <Link href={`/cabinet/trips/${r.id}/invoice/freight`}>{asCustomer ? "на фрахт" : "рахунок"}</Link>
                          {asCustomer && <Link href={`/cabinet/trips/${r.id}/invoice/commission`}>на комісію</Link>}
                        </span>
                      ) : (
                        <span className="text-[12px] text-quiet">після доставки</span>
                      )}
                    </td>
                    {asCustomer && (
                      <td className="text-right">
                        {r.can_reserve && (
                          <CanDo hide>
                            <button
                              className="btn"
                              disabled={action.busy}
                              title="Імітація банку: справжній резерв — після договору з банком"
                              onClick={() => action.run(`trips/${r.id}/reserve`)}
                            >
                              Зарезервувати
                            </button>
                          </CanDo>
                        )}
                        {r.status === "awaiting" && !r.can_reserve && (
                          <span className="text-[12px] text-quiet">після підпису договору</span>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty>{section ? "Немає рейсів із таким станом оплати." : "Тут з’являться гроші за рейсами, щойно буде перший рейс."}</Empty>
          )}
        </div>
      </div>
    </>
  );
}
