"use client";

import Link from "next/link";
import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import { fmtHours } from "@/components/IdleTime";
import { Badge, ControlPanel, DateRange, Empty, LoadMore, Loading } from "@/components/ui";
import { useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import { CanDo, ROLE_HINTS, useAccess, useSession } from "@/lib/session";
import type { CompensationFinance } from "@/lib/types"; // компенсації (задача 2.7)
import type { CorrectionFinance } from "@/lib/types"; // коригування рахунків (хвиля 6)
import type { FreightBillLink } from "@/lib/types"; // рахунок і акт на фрахт з вибраних ТТН
import FreightBills from "@/components/FreightBills";
import { useAction } from "@/lib/useAction";
// місячний акт платформи й акт звірки
import PlatformActs from "@/components/PlatformActs";
import ReconciliationForm from "@/components/ReconciliationForm";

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
  /** null — свій транспорт (без ставки) */
  rate: number | null;
  rate_suffix: string;
  /** власний транспорт замовника: без фрахту, плати платформи, резерву й рахунків */
  own_fleet?: boolean;
  freight: number;
  /** Простій понад норму: доплата понад резерв за рахунком на фрахт, без плати платформи. */
  idle: number;
  idle_hours: number;
  idle_final: boolean;
  status: "awaiting" | "reserved" | "paid" | "refund" | "dispute" | "own";
  status_display: string;
  /** Спір: заморожено лише суму вимог (не весь резерв). */
  frozen?: number;
  reserved_at: string | null;
  paid_at: string | null;
  // лише замовнику
  /** Плата платформи, грн (у старих резервах — комісія percent % від фрахту). */
  commission?: number;
  fee_per_t?: number | null;
  percent?: number | null;
  total?: number;
  reserved_amount?: number | null;
  can_reserve?: boolean;
  /** Компенсації (задача 2.7): утримано / до виплати — лише показ. */
  compensation?: CompensationFinance | null;
  /** переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці (без плати платформи) */
  redirect: number;
  redirect_reserved: number;
  redirect_to_reserve?: number;
  can_reserve_redirect?: boolean;
  /** коригування рахунків (хвиля 6): різниця до виставлених рахунків — до повернення / до доплати */
  correction?: CorrectionFinance | null;
  /** рахунок і акт на фрахт, куди увійшла ТТН (null — ще не в рахунку) */
  freight_bill?: FreightBillLink | null;
  /** старий рахунок на фрахт за рейс (до 31.12.2026) */
  legacy_freight_invoice?: boolean;
  /** перевізнику: чому ТТН ще не можна включити в рахунок ("" — можна) */
  bill_blocked?: string;
};
/** Розділ однієї сторони. totals і counts — по всіх рейсах фільтра (дати, пошук), а не лише по сторінці. */
type Section = { rows: Row[]; totals: Record<string, number>; counts: Record<string, number>; count: number };
/** fee_per_t — ставка для вашої компанії на сьогодні; fee_until/fee_note — якщо діє індивідуальний тариф (пільга). */
type Finance = { fee_per_t: number; fee_until: string | null; fee_note: string; customer: Section | null; carrier: Section | null };

const pickSection = (d: Finance) => {
  const s = d.customer ?? d.carrier;
  return { rows: s?.rows ?? [], count: s?.count ?? 0 };
};

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="sheet min-w-40 flex-1 p-3">
      <div className="text-[12px] text-quiet">{label}</div>
      <div className="text-[18px] font-semibold">{value}</div>
      {hint && <div className="text-[11px] text-quiet">{hint}</div>}
    </div>
  );
}

/** коригування рахунків (хвиля 6): разом за коригуваннями до виставлених рахунків — лише якщо вони є. */
function CorrectionTiles({ t }: { t: Record<string, number> }) {
  const refund = Number(t.correction_refund ?? 0);
  const topup = Number(t.correction_topup ?? 0);
  return (
    <>
      {refund > 0 && <Tile label="Коригування: до повернення" value={fmtUah(refund)} hint="замовнику за коригуваннями рахунків" />}
      {topup > 0 && <Tile label="Коригування: до доплати" value={fmtUah(topup)} hint="замовником за коригуваннями рахунків" />}
    </>
  );
}

const FILTERS = { all: "Усі", awaiting: "Очікують резерву", reserved: "У резерві", paid: "Виплачено", own: "Свій транспорт" } as const;
// «У резерві» показує й заморожені спором
const PAY: Record<keyof typeof FILTERS, string[] | null> = {
  all: null,
  awaiting: ["awaiting"],
  reserved: ["reserved", "dispute"],
  paid: ["paid"],
  own: ["own"], // власний транспорт: без оплати
};

/** З-5 (замовник): фрахт, плата платформи, резерви. Р-4 (перевізник): виплати й резерв. */
export default function FinanceView() {
  const { company } = useSession();
  const canReserve = useAccess().can("reserve"); // резервує керівник або бухгалтер (docs/roles-draft.md)
  const [filter, setFilter] = useState<keyof typeof FILTERS>("all");
  const [query, setQuery] = useState("");
  const [range, setRange] = useState({ from: "", to: "" });
  const q = useDebounced(query.trim());
  // Лише потрібна сторона; компанія-замовник і перевізник водночас отримує обидві (як раніше).
  const side = company.is_customer && company.is_carrier ? null : company.is_customer ? "customer" : "carrier";
  const list = usePagedList<Row, Finance>(
    withParams("finance", { side, pay: PAY[filter]?.join(","), q, date_from: range.from, date_to: range.to }),
    pickSection,
  );
  const action = useAction(list.reload);
  const data = list.data;
  if (!data) return <Loading error={list.error} loading={list.loading} />;

  const asCustomer = company.is_customer && !!data.customer;
  const section = asCustomer ? data.customer : company.is_carrier ? data.carrier : null;
  const t = section?.totals ?? {};
  const c = section?.counts ?? {};
  const tabCount = (k: keyof typeof FILTERS) =>
    Object.entries(c).reduce((sum, [code, n]) => (!PAY[k] || PAY[k]!.includes(code) ? sum + n : sum), 0);
  const rows = list.rows;
  const fee = fmtNum(data.fee_per_t);
  const until = data.fee_until ? ` по ${fmtDate(data.fee_until)}` : "";
  const feeHint = data.fee_note ? `${data.fee_note}${until}` : "у резерві й виплачених";

  return (
    <>
      <ControlPanel title={asCustomer ? "Фінанси" : "Виплати"}>
        <div className="flex flex-wrap gap-1" role="group" aria-label="Фільтр оплат">
          {Object.entries(FILTERS)
            // власний транспорт — вкладка лише тим, у кого такі рейси є
            .filter(([k]) => k !== "own" || filter === "own" || (c.own ?? 0) > 0)
            .map(([k, label]) => (
            <button
              key={k}
              aria-pressed={filter === k}
              className={filter === k ? "btn" : "btn-secondary"}
              onClick={() => setFilter(k as keyof typeof FILTERS)}
            >
              {label} {section && <span className="opacity-75">{tabCount(k as keyof typeof FILTERS)}</span>}
            </button>
          ))}
        </div>
        <input
          type="search"
          placeholder="Пошук: ТТН, № замовлення, компанія…"
          aria-label="Пошук рейсів"
          className="field w-full sm:w-56"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <DateRange label="Рейс" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
        {/* Реєстри для бухгалтерії в Excel — з тими самими фільтрами, що на екрані: стан оплати, пошук, період */}
        <ExcelLink report="finance" params={{ payment: PAY[filter]?.join(","), q, date_from: range.from, date_to: range.to }} />
        <ExcelLink report="invoices" label="Рахунки в Excel" params={{ q, date_from: range.from, date_to: range.to }} />
        {/* компенсації (задача 2.7): реєстр претензій і актів */}
        <ExcelLink report="compensations" label="Компенсації в Excel" params={{ q, date_from: range.from, date_to: range.to }} />
        {/* коригування рахунків (хвиля 6): реєстр коригувань до рахунків (дата коригування) */}
        <ExcelLink report="corrections" label="Коригування в Excel" params={{ q, date_from: range.from, date_to: range.to }} />
      </ControlPanel>
      {action.error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-800">{action.error}</p>}

      <div className="space-y-3 p-3 sm:p-4">
        {asCustomer ? (
          <div className="flex flex-wrap gap-3">
            <Tile label="Потрібно зарезервувати" value={fmtUah(t.awaiting ?? 0)} hint="фрахт + плата платформи за планом" />
            <Tile label="У резерві" value={fmtUah(t.reserved ?? 0)} hint="виплатиться після приймання" />
            <Tile label="Виплачено перевізникам" value={fmtUah(t.paid ?? 0)} hint="разом із платою платформи" />
            <Tile label={`Плата платформи ${fee} грн/т`} value={fmtUah(t.commission ?? 0)} hint={feeHint} />
            <Tile label="Простої понад норму" value={fmtUah(t.idle ?? 0)} hint="доплата понад резерв, без плати платформи" />
            {/* переадресація: доплата */}
            {Number(t.redirect ?? 0) > 0 && (
              <Tile label="Доплати за зміну маршруту" value={fmtUah(t.redirect ?? 0)}
                hint={Number(t.redirect_awaiting ?? 0) > 0 ? `ще зарезервувати ${fmtUah(t.redirect_awaiting)}` : "усе в резерві; без плати платформи"} />
            )}
            {/* коригування рахунків (хвиля 6) */}
            <CorrectionTiles t={t} />
          </div>
        ) : (
          <div className="flex flex-wrap gap-3">
            <Tile label="Очікує резерву замовником" value={fmtUah(t.awaiting ?? 0)} />
            <Tile label="У резерві" value={fmtUah(t.reserved ?? 0)} hint="гроші гарантовано, виплата після приймання" />
            <Tile label="Виплачено" value={fmtUah(t.paid ?? 0)} hint="фрахт повністю, без утримань" />
            <Tile label="Простої понад норму" value={fmtUah(t.idle ?? 0)} hint="замовник доплачує за рахунком на фрахт" />
            {Number(t.redirect ?? 0) > 0 && (
              <Tile label="Доплати за зміну маршруту" value={fmtUah(t.redirect ?? 0)} hint={`у резерві ${fmtUah(t.redirect_reserved ?? 0)}`} />
            )}
            {/* коригування рахунків (хвиля 6) */}
            <CorrectionTiles t={t} />
          </div>
        )}

        <p className="text-[12px] text-quiet">
          {asCustomer
            ? `Оплата кожного рейсу резервується до підтвердження доставки. Перевізник отримує фрахт після підпису акта одержувачем; плата платформи — ${fee} грн за тонну ваги рейсу понад фрахт${data.fee_note ? ` (${data.fee_note.toLowerCase()}${until}; ставка фіксується в момент резерву)` : ""}. `
            : "Замовник резервує оплату кожного рейсу заздалегідь; гроші надходять вам, щойно одержувач підпише акт приймання. "}
          Банк поки імітується: резерв — кнопкою, без реального переказу. Сума за тонну перераховується за вагою на вивантаженні.
          {" "}Простій понад норму в резерв не входить (резерв робиться до рейсу): {asCustomer ? "ви доплачуєте" : "замовник доплачує"} його
          окремою колонкою в рахунку й акті на фрахт, плата платформи на простій не нараховується.
          {" "}Рахунок і акт на фрахт перевізник формує сам з кількох доставлених ТТН одного замовника (одна ТТН — один рядок).
          {" "}Доплата за переадресацію чи переїзд і простій на попередній точці — окремими рядками в рахунку на фрахт; вони
          резервуються окремою сумою (разом із фрахтом або кнопкою «Зарезервувати доплату»), плата платформи на них не нараховується.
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
                  <th className="num" title="переадресація чи переїзд: доплата й простій на попередній точці">Зміна маршруту</th>
                  {asCustomer && <th className="num">Плата платформи</th>}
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
                    {r.own_fleet ? (
                      <td colSpan={2} className="text-center text-[12px] text-quiet" title="Власний транспорт: без договору-заявки, фрахту й плати платформи">свій транспорт</td>
                    ) : (
                      <>
                        <td className="num whitespace-nowrap">{fmtNum(r.rate ?? 0)} {r.rate_suffix}</td>
                        <td className="num whitespace-nowrap">{fmtUah(r.freight)}</td>
                      </>
                    )}
                    <td className="num whitespace-nowrap" title="понад норму; доплачується понад резерв">
                      {r.idle ? fmtUah(r.idle) : <span className="text-quiet">—</span>}
                      {r.idle > 0 && (
                        <div className="text-[11px] text-quiet">{fmtHours(r.idle_hours)}{!r.idle_final && ", ще не остаточно"}</div>
                      )}
                    </td>
                    {/* переадресація: доплата */}
                    <td className="num whitespace-nowrap" title="доплата за зміну маршруту; окремий рядок у рахунку на фрахт">
                      {Number(r.redirect) > 0 ? fmtUah(r.redirect) : <span className="text-quiet">—</span>}
                      {Number(r.redirect) > 0 && (
                        <div className="text-[11px] text-quiet">
                          {Number(r.redirect_reserved) >= Number(r.redirect) ? "у резерві"
                            : Number(r.redirect_reserved) > 0 ? `у резерві ${fmtUah(r.redirect_reserved)}` : "не зарезервовано"}
                        </div>
                      )}
                    </td>
                    {asCustomer && <td className="num whitespace-nowrap">{r.own_fleet ? <span className="text-quiet">—</span> : fmtUah(r.commission ?? 0)}</td>}
                    {asCustomer && r.own_fleet && <td className="num text-quiet">—</td>}
                    {asCustomer && !r.own_fleet && (
                      <td className="num whitespace-nowrap font-semibold">
                        {fmtUah(r.total ?? 0)}
                        {r.reserved_amount != null && r.reserved_amount !== r.total && (
                          <div className="text-[11px] font-normal text-quiet">резерв {fmtUah(r.reserved_amount)}</div>
                        )}
                        {/* переадресація: доплата резервується разом із фрахтом, але окремою сумою */}
                        {r.reserved_amount == null && Number(r.redirect) > 0 && (
                          <div className="text-[11px] font-normal text-quiet">+ доплата {fmtUah(r.redirect)} у резерв окремо</div>
                        )}
                      </td>
                    )}
                    <td className="whitespace-nowrap">
                      <Badge code={r.status}>{r.status_display}</Badge>
                      {(r.paid_at || r.reserved_at) && (
                        <div className="text-[11px] text-quiet">{fmtDateTime(r.paid_at ?? r.reserved_at)}</div>
                      )}
                      {/* компенсації (задача 2.7): лише показ, реального утримання до банку немає */}
                      {r.compensation && (Number(r.compensation.refund) > 0 || Number(r.compensation.idle_correction) !== 0) && (
                        <div className="text-[11px]" title="Компенсація за актом врегулювання; рух грошей — після підключення банку">
                          {Number(r.compensation.refund) > 0 && (
                            <>
                              <div className="text-red-800">
                                {r.compensation.final ? "утримано" : "до утримання (акт не підписано)"} {fmtUah(r.compensation.refund)}
                              </div>
                              <div>до виплати {fmtUah(r.compensation.payout)}</div>
                            </>
                          )}
                          {Number(r.compensation.idle_correction) !== 0 && (
                            <div>коригування простою {Number(r.compensation.idle_correction) > 0 ? "+" : "−"}{fmtUah(Math.abs(Number(r.compensation.idle_correction)))}</div>
                          )}
                        </div>
                      )}
                      {/* коригування рахунків (хвиля 6): лише показ, реального руху грошей до банку немає */}
                      {r.correction && Number(r.correction.total) !== 0 && (
                        <div className="text-[11px]" title={`Коригування до рахунків: ${r.correction.numbers.join(", ")}`}>
                          {Number(r.correction.total) < 0
                            ? <span className="text-emerald-800">коригування: до повернення {fmtUah(r.correction.refund)}</span>
                            : <span className="text-red-800">коригування: до доплати {fmtUah(r.correction.topup)}</span>}
                        </div>
                      )}
                    </td>
                    <td className="whitespace-nowrap">
                      {/* На фрахт — рахунок і акт перевізника з вибраних ТТН; на послуги платформи — сам, після доставки */}
                      {r.own_fleet ? (
                        <span className="text-[12px] text-quiet">не виставляються</span>
                      ) : r.trip_status === "delivered" ? (
                        <span className="flex flex-col text-[12px]">
                          {r.freight_bill ? (
                            <Link href={`/cabinet/finance/freight-bills/${r.freight_bill.id}`} title={r.freight_bill.state_display}>
                              фрахт: № {r.freight_bill.invoice_number} / {r.freight_bill.act_number}
                            </Link>
                          ) : r.legacy_freight_invoice ? (
                            <Link href={`/cabinet/trips/${r.id}/invoice/freight`}>на фрахт (за рейс)</Link>
                          ) : (
                            <span className="text-quiet" title={r.bill_blocked || undefined}>
                              фрахт: ще не в рахунку{r.bill_blocked ? " ⓘ" : ""}
                            </span>
                          )}
                          {asCustomer && <Link href={`/cabinet/trips/${r.id}/invoice/commission`}>на послуги платформи</Link>}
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
                        {r.can_reserve_redirect && (
                          <CanDo hide>
                            <button
                              className="btn"
                              disabled={action.busy}
                              title="Додатковий резерв погодженої доплати за зміну маршруту (імітація банку)"
                              onClick={() => action.run(`trips/${r.id}/reserve-redirect`)}
                            >
                              Зарезервувати доплату {fmtUah(r.redirect_to_reserve ?? 0)}
                            </button>
                          </CanDo>
                        )}
                        {r.status === "awaiting" && !r.can_reserve && (
                          <span className="text-[12px] text-quiet">{canReserve ? "після підпису договору" : ROLE_HINTS.reserve}</span>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty>{section ? "Немає рейсів за цим фільтром." : "Тут з’являться гроші за рейсами, щойно буде перший рейс."}</Empty>
          )}
          <LoadMore shown={rows.length} total={list.count} hasMore={list.hasMore} loading={list.loading} onMore={list.more} />
        </div>
        {/* рахунки й акти на фрахт з вибраних ТТН — обом сторонам */}
        {section && <FreightBills asCarrier={!asCustomer} />}
        {/* місячний акт платформи (замовнику) й акт звірки з контрагентом чи платформою */}
        {asCustomer && <PlatformActs />}
        <ReconciliationForm />
      </div>
    </>
  );
}
