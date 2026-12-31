"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { CustomerReviewsList } from "@/components/CustomerReviews";
import { CarrierRatingLine, CarrierReviewsList } from "@/components/Reviews";
import { Badge, ControlPanel, Empty, Field, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtPeriod, fmtT } from "@/lib/format";
import type { CounterpartyDetail } from "@/lib/types";
// акт звірки з контрагентом (суми — лише посадам із правом «суми»)
import ReconciliationForm from "@/components/ReconciliationForm";
import { useAccess } from "@/lib/session";

/** С-5. Картка контрагента (компанія, з якою є договір-заявка або рейс): реквізити для партнера,
 *  спільні замовлення й рейси. */
export default function CounterpartyView() {
  const { id } = useParams<{ id: string }>();
  const { data: c, error, loading } = useApi<CounterpartyDetail>(`counterparties/${id}`);
  const crumbs = [{ label: "Контрагенти", href: "/cabinet/counterparties" }];
  const seesMoney = useAccess().seesMoney; // акт звірки

  if (!c) {
    return (
      <>
        <ControlPanel crumbs={crumbs} title="Контрагент" />
        <Loading error={error} loading={loading} />
      </>
    );
  }

  return (
    <>
      <ControlPanel crumbs={crumbs} title={c.title} />
      <div className="grid gap-3 p-3 sm:gap-4 sm:p-4 lg:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
        <div className="flex flex-col gap-4">
          <section className="sheet">
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Реквізити</h2>
            <dl>
              <Field label="Назва">{c.title}</Field>
              <Field label="ЄДРПОУ / РНОКПП"><span className="tabular-nums">{c.code}</span></Field>
              <Field label="Юридична адреса">{c.legal_address}</Field>
              <Field label="Телефон">
                {c.phone && <a href={`tel:${c.phone.replace(/[^\d+]/g, "")}`}>{c.phone}</a>}
              </Field>
              <Field label="E-mail">
                {c.email ? <a href={`mailto:${c.email}`} className="break-all">{c.email}</a> : <span className="text-quiet">не вказано</span>}
              </Field>
              <Field label="Акредитація">{c.accreditation_display}</Field>
              <Field label="Ролі на платформі">{c.platform_roles.join(", ")}</Field>
              <Field label="Щодо нас">{c.roles.map((r) => r.label).join(", ")}</Field>
              {c.rating && <Field label="Рейтинг"><CarrierRatingLine rating={c.rating} /></Field>}
            </dl>
          </section>
          {/* акт звірки: гроші є лише з замовником чи перевізником */}
          {seesMoney && c.roles.some((r) => r.code === "customer" || r.code === "carrier") && (
            <ReconciliationForm counterpartyId={c.id} />
          )}
          {c.reviews_visible ? (
            <section className="sheet">
              <h2 className="mb-2 text-[13px] font-semibold text-plum">Відгуки замовників</h2>
              <CarrierReviewsList carrierId={c.id} limit={5} />
            </section>
          ) : (
            c.rating && (
              <section className="sheet">
                <h2 className="mb-2 text-[13px] font-semibold text-plum">Відгуки замовників</h2>
                <p className="text-[12px] text-quiet">Відгуки про перевізників бачать акредитовані замовники платформи.</p>
              </section>
            )
          )}
          {c.customer_reviews_visible && (
            <section className="sheet">
              <h2 className="mb-2 text-[13px] font-semibold text-plum">Відгуки перевізників про замовника</h2>
              <CustomerReviewsList customerId={c.id} limit={5} />
            </section>
          )}
        </div>

        <div className="flex flex-col gap-4">
          <section className="sheet p-0">
            <h2 className="px-4 pt-3 pb-2 text-[13px] font-semibold text-plum">
              Спільні замовлення <span className="font-normal text-quiet">{c.orders.length}</span>
            </h2>
            {c.orders.length ? (
              <div className="overflow-x-auto">
                <table className="list min-w-[560px]">
                  <thead>
                    <tr><th>№</th><th>Вантаж</th><th className="num">Обсяг</th><th>Завантаження</th><th>Статус</th></tr>
                  </thead>
                  <tbody>
                    {c.orders.map((o) => (
                      <tr key={o.id}>
                        <td className="font-semibold">
                          {o.can_open ? (
                            <Link href={`/cabinet/orders/${o.id}`}>№{o.number}</Link>
                          ) : (
                            <span title="Картки замовлення у вашому кабінеті немає">№{o.number}</span>
                          )}
                        </td>
                        <td>{o.cargo_name}</td>
                        <td className="num">{fmtT(o.total_t)}</td>
                        <td className="whitespace-nowrap">{fmtPeriod(o.date_from, o.date_to)}</td>
                        <td><Badge code={o.status}>{o.status_display}</Badge></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>Спільних замовлень немає.</Empty>
            )}
          </section>

          <section className="sheet p-0">
            <h2 className="px-4 pt-3 pb-2 text-[13px] font-semibold text-plum">
              Спільні рейси <span className="font-normal text-quiet">{c.trips.length}</span>
            </h2>
            {c.trips.length ? (
              <div className="overflow-x-auto">
                <table className="list min-w-[480px]">
                  <thead>
                    <tr><th>ТТН</th><th>Замовлення</th><th>Дата</th><th>Статус</th></tr>
                  </thead>
                  <tbody>
                    {c.trips.map((t) => (
                      <tr key={t.id}>
                        <td className="font-semibold"><Link href={`/cabinet/trips/${t.id}`}>{t.ttn_number}</Link></td>
                        <td>{t.order_number ? `№${t.order_number}` : "—"}</td>
                        <td>{fmtDate(t.date)}</td>
                        <td><Badge code={t.status}>{t.status_display}</Badge></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>Спільних рейсів ще немає.</Empty>
            )}
          </section>
        </div>
      </div>
    </>
  );
}
