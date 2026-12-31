"use client";

import Link from "next/link";
import { Fragment, useState } from "react";
import { useParams } from "next/navigation";
import AssignTrip from "@/components/AssignTrip";
import { idleTerms } from "@/components/IdleTime";
import { LoadingWindowForm, loadingWindow } from "@/components/LoadingWindow";
import { cancelTerms } from "@/components/TripChanges";
import OrderInsurance from "@/components/OrderInsurance";
import OrderShareLinks from "@/components/OrderShareLinks"; // посилання на замовлення для знайомих перевізників
import { PointLine } from "@/components/PointBits";
import { CarrierRatingLine, CarrierReviewsList } from "@/components/Reviews";
import TripsTable from "@/components/TripsTable";
import { Badge, ControlPanel, Empty, Field, Loading, ProgressBar } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import { CanDo, useAccess, useSession } from "@/lib/session";
import { useAction } from "@/lib/useAction";
import type { OrderDetail, Trip } from "@/lib/types";

type Tab = "allocations" | "offers" | "trips";

/** З-3. Картка замовлення: що веземо, звідки й куди, хто везе, рейси й прогрес за вагою. */
export default function OrderView() {
  const { id } = useParams<{ id: string }>();
  const { me, company } = useSession();
  const { can, seesMoney } = useAccess();
  const { data: o, error, loading, reload } = useApi<OrderDetail>(`orders/${id}`);
  const trips = useApi<Trip[]>(`trips?order=${id}`);
  const [chosenTab, setTab] = useState<Tab | null>(null);
  const [assigning, setAssigning] = useState<number | null>(null);
  const [acceptTrips, setAcceptTrips] = useState<Record<number, string>>({});
  const [reviewsOf, setReviewsOf] = useState<number | null>(null); // пропозиція, для якої відкрито відгуки
  const [closing, setClosing] = useState<"complete" | "cancel" | null>(null); // форма причини закриття
  const [reason, setReason] = useState("");
  // власний транспорт: форма «Везти своїм транспортом» і «Повернути на ринок» (рейсів)
  const [ownForm, setOwnForm] = useState(false);
  const [ownTrips, setOwnTrips] = useState("");
  const [releaseTrips, setReleaseTrips] = useState<Record<number, string>>({});
  const [windowOpen, setWindowOpen] = useState(false); // хвиля 4: зміна вікна завантаження
  const refresh = () => {
    reload();
    trips.reload();
  };
  const action = useAction(refresh);

  if (!o) {
    return (
      <>
        <ControlPanel crumbs={[{ label: "Замовлення", href: "/cabinet/orders" }]} title="…" />
        <Loading error={error} loading={loading} />
      </>
    );
  }

  const isCustomer = o.my_roles.includes("customer");
  const myIds = new Set(me.memberships.map((m) => m.company.id));
  const freeTrips = o.planned_trips - o.allocated_trips;
  // власний транспорт: замовник, що водночас перевізник, забирає вільні рейси під свій автопарк
  const canTakeOwn =
    isCustomer && company.is_carrier && freeTrips > 0 && ["published", "contracting", "in_progress"].includes(o.status);
  // Поки обсяг не розподілено, а пропозиції вже є, — одразу показуємо пропозиції
  const tab: Tab = chosenTab ?? (o.allocations.length === 0 && o.offers.length > 0 ? "offers" : "allocations");
  const suffix = o.rate_unit === "per_t" ? "грн/т" : "грн/рейс";
  const tabs: { key: Tab; label: string; count: number; show: boolean }[] = [
    { key: "allocations", label: "Розподіл і договори", count: o.allocations.length, show: true },
    { key: "offers", label: "Пропозиції", count: o.offers.length, show: isCustomer || o.offers.length > 0 },
    { key: "trips", label: "Рейси (ТТН)", count: trips.data?.length ?? 0, show: true },
  ];

  return (
    <>
      <ControlPanel crumbs={[{ label: "Замовлення", href: "/cabinet/orders" }]} title={`№${o.number}`}>
        <Badge code={o.status}>{o.status_display}</Badge>
        {isCustomer && o.status === "draft" && (
          <CanDo trade action="orders">
            <button className="btn" disabled={action.busy} onClick={() => action.run(`orders/${o.id}/publish`)}>Опублікувати</button>
          </CanDo>
        )}
        {canTakeOwn && (
          <CanDo trade action="orders">
            <button
              className="btn-secondary"
              title="Частину рейсів везе ваш автопарк: без договору-заявки, рахунків і плати платформи"
              onClick={() => setOwnForm(!ownForm)}
            >
              Везти своїм транспортом
            </button>
          </CanDo>
        )}
        {o.closing.can_complete && (
          <CanDo hide>
            <button className="btn-secondary" onClick={() => setClosing(closing === "complete" ? null : "complete")}>Завершити замовлення</button>
          </CanDo>
        )}
        {isCustomer && !["completed", "cancelled"].includes(o.status) && (
          <CanDo hide action="orders">
            <button className="btn-secondary" onClick={() => setWindowOpen(!windowOpen)}>Змінити вікно завантаження</button>
          </CanDo>
        )}
        {o.closing.can_cancel && (
          <CanDo hide>
            <button className="btn-secondary" onClick={() => setClosing(closing === "cancel" ? null : "cancel")}>Скасувати замовлення</button>
          </CanDo>
        )}
      </ControlPanel>
      {action.error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-800">{action.error}</p>}
      {windowOpen && <LoadingWindowForm order={o} onDone={refresh} onCancel={() => setWindowOpen(false)} />}
      {closing && (
        <form
          className="flex flex-wrap items-end gap-2 border-b border-line bg-amber-50 px-4 py-3"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await action.run(`orders/${o.id}/${closing}`, { reason })) {
              setClosing(null);
              setReason("");
            }
          }}
        >
          <label className="flex min-w-64 flex-1 flex-col gap-1 text-[12px]">
            {closing === "complete"
              ? `Чому завершуєте без повного обсягу? Доставлено ${fmtNum(o.progress.delivered_t, 3)} з ${fmtNum(o.total_t, 3)} т. Нові рейси за замовленням більше не призначатимуться, перевізники отримають сповіщення.`
              : "Причина скасування. Перевізники з пропозиціями й договорами отримають сповіщення."}
            <input className="field" required minLength={5} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button className="btn" disabled={action.busy || reason.trim().length < 5}>
            {closing === "complete" ? "Завершити" : "Скасувати замовлення"}
          </button>
          <button type="button" className="btn-secondary" onClick={() => setClosing(null)}>Не зараз</button>
        </form>
      )}
      {ownForm && canTakeOwn && (
        <form
          className="flex flex-wrap items-end gap-2 border-b border-line bg-teal-50 px-4 py-3"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await action.run(`orders/${o.id}/own-trips`, { trips: ownTrips || String(freeTrips) })) {
              setOwnForm(false);
              setOwnTrips("");
              setTab("allocations");
            }
          }}
        >
          <label className="flex flex-col gap-1 text-[12px]">
            Скільки рейсів везе ваш автопарк (вільних {freeTrips})
            <input
              className="field w-24 text-right"
              inputMode="numeric"
              value={ownTrips || String(freeTrips)}
              onChange={(e) => setOwnTrips(e.target.value)}
            />
          </label>
          <p className="max-w-md text-[12px] text-quiet">
            Для власних рейсів немає договору-заявки, рахунків, резерву й плати платформи. ТТН, водій, трекінг і вага — як завжди.
            Решта рейсів лишається на ринку для перевізників.
          </p>
          <button className="btn" disabled={action.busy}>Взяти рейси</button>
          <button type="button" className="btn-secondary" onClick={() => setOwnForm(false)}>Не зараз</button>
        </form>
      )}
      {o.closing.closed_at && (
        <p className="border-b border-line bg-neutral-50 px-4 py-2 text-[12px]">
          {o.status === "cancelled" ? "Скасовано" : o.closing.auto ? "Завершено автоматично" : "Завершено замовником"} {fmtDateTime(o.closing.closed_at)}
          {o.closing.reason && <span className="text-quiet"> · {o.closing.reason}</span>}
        </p>
      )}
      {isCustomer && o.status === "in_progress" && !o.closing.can_complete && (o.closing.blockers?.length ?? 0) > 0 && (
        <p className="border-b border-line px-4 py-1.5 text-[12px] text-quiet">
          Замовлення завершиться само, коли всі рейси буде доставлено (допуск недобору ваги — {fmtNum(o.closing.tolerance_percent ?? 2)} %). Зараз: {o.closing.blockers?.join("; ")}.
        </p>
      )}

      <div className="flex flex-col gap-3 p-3 sm:gap-4 sm:p-4">
        <section className="sheet">
          <div className="mb-3 flex flex-wrap items-baseline gap-x-6 gap-y-1">
            <h2 className="text-[17px] font-semibold">{o.cargo_name}</h2>
            <span className="text-quiet">{fmtNum(o.total_t, 3)} т · {o.planned_trips} рейсів по {fmtNum(o.trip_t, 3)} т</span>
          </div>

          <div className="grid gap-x-8 lg:grid-cols-2">
            <dl>
              <Field label="Замовник">{o.customer.title}</Field>
              <Field label="Вантажовідправник">{o.shipper.title}</Field>
              <Field label="Вантажоодержувач">{o.consignee.title}</Field>
              <Field label="Вид вантажу">{o.cargo_type}</Field>
              <Field label="Ціна вантажу">{o.cargo_price_per_t ? `${fmtUah(o.cargo_price_per_t)} за т` : ""}</Field>
              <Field label="Ставка ПДВ вантажу">{o.ttn_vat_rate === "none" && o.vat_rate !== "none" ? "без ПДВ (відправник — не платник ПДВ)" : o.vat_rate_display}</Field>
              {/* компенсації (задача 2.7) */}
              <Field label="Норма убутку">
                {`${String(o.loss_norm_percent).replace(".", ",")} %${o.natural_loss_percent == null ? " (з довідника)" : ""}`}
                {Number(o.scale_tolerance_percent) > 0 && `, похибка ваг ${String(o.scale_tolerance_percent).replace(".", ",")} %`}
              </Field>
              {o.rate_unit === "per_t" && <Field label="Фрахт за тонну">{o.freight_weight_display}</Field>}
              <Field label="Пакування">{o.packaging}</Field>
              <Field label="Супровідні документи">{o.accompanying_docs}</Field>
            </dl>
            <dl>
              <Field label="Завантаження">
                <PointLine p={o.loading_point} note={o.loading_point_note} />
              </Field>
              <Field label="Вивантаження">
                <PointLine p={o.unloading_point} note={o.unloading_point_note} />
              </Field>
              <Field label="Відстань">{o.distance_km ? `${o.distance_km} км` : ""}</Field>
              <Field label="Вікно завантаження">{loadingWindow(o)}</Field>
              <Field label="Кузов">{o.body_display}{o.temperature && `, ${o.temperature}`}</Field>
              <Field label="Ставка">{o.rate_unit_display}</Field>
              {isCustomer && seesMoney && <Field label="Бюджет">{o.budget_rate ? `${fmtNum(o.budget_rate)} ${suffix}` : "запит цін"}</Field>}
              <Field label="Простої">{idleTerms(o)}</Field>
              <Field label="Скасування рейсу замовником">{cancelTerms(o.idle_run_percent)}</Field>
            </dl>
          </div>
          {o.notes && <p className="mt-3 border-t border-line pt-2 text-[12px] text-neutral-700">{o.notes}</p>}
          <OrderInsurance order={o} canEdit={isCustomer && can("orders") && o.status !== "cancelled"} onSaved={reload} />

          <div className="mt-4 border-t border-line pt-3">
            <div className="mb-1 flex flex-wrap justify-between gap-2 text-[12px]">
              <span className="font-semibold">Виконання за вагою на вивантаженні: {o.progress.percent}%</span>
              <span className="text-quiet">
                доставлено {fmtNum(o.progress.delivered_t, 3)} з {fmtNum(o.total_t, 3)} т · {o.progress.delivered_trips} з {o.planned_trips} рейсів ·
                в дорозі {o.progress.active_trips} · заплановано {o.progress.planned_trips}
              </span>
            </div>
            <ProgressBar percent={o.progress.percent} />
          </div>
        </section>

        {/* посилання на замовлення для знайомих перевізників (рішення 30.12.2026) */}
        {isCustomer && can("orders") && <OrderShareLinks orderId={o.id} />}

        <section className="sheet p-0">
          <div className="flex gap-1 overflow-x-auto border-b border-line px-1 sm:px-3" role="tablist">
            {tabs.filter((t) => t.show).map((t) => (
              <button
                key={t.key}
                role="tab"
                aria-selected={tab === t.key}
                onClick={() => setTab(t.key)}
                className={`-mb-px shrink-0 border-b-2 px-3 whitespace-nowrap pointer-coarse:py-2.5 py-2 text-[13px] ${tab === t.key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
              >
                {t.label} <span className="text-quiet">{t.count}</span>
              </button>
            ))}
          </div>

          {tab === "allocations" &&
            (o.allocations.length ? (
              <div className="overflow-x-auto">
              <table className="list min-w-[640px]">
                <thead>
                  <tr>
                    <th>Перевізник</th>
                    <th className="num">Рейсів</th>
                    <th className="num">Обсяг, т</th>
                    <th className="num">Ставка</th>
                    <th className="num">Сума</th>
                    <th>Договір-заявка</th>
                    <th>Стан</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {o.allocations.map((a) => {
                    const mine = myIds.has(a.carrier.id);
                    const own = !!a.own_fleet; // власний транспорт замовника
                    const unused = own ? a.trips - (a.used_trips ?? 0) : 0;
                    const canSign =
                      (isCustomer && a.contract_status === "draft") || (mine && a.contract_status === "signed_customer");
                    return (
                    <Fragment key={a.id}>
                    <tr>
                      <td>
                        {own ? <span className="font-semibold">Свій транспорт</span> : a.carrier.title}
                        <div>{own ? <span className="text-[12px] text-quiet">{a.carrier.title}</span> : <CarrierRatingLine rating={a.carrier_rating} />}</div>
                      </td>
                      <td className="num">{a.trips}</td>
                      <td className="num">{fmtNum(a.volume_t, 3)}</td>
                      <td className="num whitespace-nowrap">{a.rate == null ? <span className="text-quiet">прихована</span> : `${fmtNum(a.rate)} ${suffix}`}</td>
                      <td className="num whitespace-nowrap">{a.amount == null ? "—" : fmtUah(a.amount)}</td>
                      <td>
                        {own ? <span className="text-quiet">без договору</span> : a.contract_number && (isCustomer || mine) ? (
                          <Link href={`/cabinet/orders/${o.id}/contract/${a.id}`} title="Відкрити для друку або PDF">{a.contract_number}</Link>
                        ) : (a.contract_number || "—")}
                      </td>
                      <td>
                        {own ? (
                          <span className="text-[12px] text-quiet">заплановано {a.used_trips ?? 0} з {a.trips}</span>
                        ) : (
                          <Badge code={a.contract_status}>{a.contract_status_display}</Badge>
                        )}
                        {a.signed_at && !own && <span className="ml-2 text-[12px] text-quiet">{fmtDateTime(a.signed_at)}</span>}
                        {/* узгодження договору (хвиля 5): непогоджена пропозиція змін */}
                        {a.negotiating && !own && (isCustomer || mine) && (
                          <Link href={`/cabinet/orders/${o.id}/contract/${a.id}`} className="ml-2 text-[12px] font-semibold text-amber-700">
                            є пропозиція змін
                          </Link>
                        )}
                      </td>
                      <td className="text-right whitespace-nowrap">
                        {!own && (isCustomer || mine) && a.contract_status !== "signed" && !["completed", "cancelled"].includes(o.status) && (
                          <Link href={`/cabinet/orders/${o.id}/contract/${a.id}`} className="btn-secondary mr-2"
                            title="Переглянути договір, запропонувати зміни чи погодити пропозицію">
                            Узгодити умови
                          </Link>
                        )}
                        {canSign && a.negotiating && (
                          <span className="text-[12px] text-quiet" title="Підписується лише погоджена обома редакція">
                            підпис — після узгодження
                          </span>
                        )}
                        {canSign && !a.negotiating && (
                          <CanDo trade action="sign">
                            <button className="btn" disabled={action.busy} onClick={() => action.run(`allocations/${a.id}/sign`)}
                              title="Імітація підпису КЕП; справжній підпис — після договору з Вчасно">
                              Підписати{isCustomer ? " як замовник" : " як перевізник"}
                            </button>
                          </CanDo>
                        )}
                        {/* Підписаний договір — уже можна планувати рейси, навіть якщо решту обсягу ще не розподілено */}
                        {mine && a.contract_status === "signed" && !["completed", "cancelled"].includes(o.status) && (
                          <CanDo hide action="trips">
                            <button className="btn-secondary" onClick={() => setAssigning(assigning === a.id ? null : a.id)}>
                              {assigning === a.id ? "Сховати" : "Призначити рейс"}
                            </button>
                          </CanDo>
                        )}
                        {/* власний транспорт: невикористані рейси — назад на ринок */}
                        {own && isCustomer && unused > 0 && !["completed", "cancelled"].includes(o.status) && (
                          <CanDo hide action="orders">
                            <span className="ml-2 inline-flex items-center gap-1">
                              <input
                                className="field w-14 text-right"
                                aria-label="Скільки рейсів повернути на ринок"
                                inputMode="numeric"
                                value={releaseTrips[a.id] ?? String(unused)}
                                onChange={(e) => setReleaseTrips((s) => ({ ...s, [a.id]: e.target.value }))}
                              />
                              <button
                                className="btn-secondary"
                                disabled={action.busy}
                                title={`Невикористаних власних рейсів: ${unused}. Вони знову стануть доступні перевізникам.`}
                                onClick={() => action.run(`allocations/${a.id}/release`, { trips: releaseTrips[a.id] ?? unused })}
                              >
                                Повернути на ринок
                              </button>
                            </span>
                          </CanDo>
                        )}
                      </td>
                    </tr>
                    {assigning === a.id && (
                      <tr>
                        <td colSpan={8} className="p-0">
                          <AssignTrip order={o} allocation={a} onDone={refresh} />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                    );
                  })}
                </tbody>
              </table>
              </div>
            ) : (
              <Empty>Обсяг ще не розподілено між перевізниками.</Empty>
            ))}

          {tab === "offers" && o.offers.length > 0 && (
            <p className="border-b border-line px-3 py-1.5 text-[12px] text-quiet">
              Пропозиції подано на умовах замовлення, зокрема щодо простою: {idleTerms(o)}.
            </p>
          )}
          {tab === "offers" &&
            (o.offers.length ? (
              <div className="overflow-x-auto">
              <table className="list min-w-[720px]">
                <thead>
                  <tr>
                    <th>Перевізник</th>
                    <th className="num">Ставка</th>
                    <th className="num">Рейсів</th>
                    <th>Коментар</th>
                    <th>Подано</th>
                    <th>Стан</th>
                    {isCustomer && o.status === "published" && <th></th>}
                  </tr>
                </thead>
                <tbody>
                  {o.offers.map((f) => (
                    <Fragment key={f.id}>
                    <tr>
                      <td>
                        {f.carrier.title}
                        <div className="flex items-center gap-2">
                          <CarrierRatingLine rating={f.carrier_rating} />
                          {isCustomer && f.carrier_rating.count > 0 && (
                            <button className="text-[12px] text-teal underline" onClick={() => setReviewsOf(reviewsOf === f.id ? null : f.id)}>
                              {reviewsOf === f.id ? "сховати" : "відгуки"}
                            </button>
                          )}
                        </div>
                      </td>
                      <td className="num whitespace-nowrap">{f.rate == null ? <span className="text-quiet">прихована</span> : `${fmtNum(f.rate)} ${suffix}`}</td>
                      <td className="num">{f.trips}</td>
                      <td>{f.comment}</td>
                      <td className="whitespace-nowrap">{fmtDateTime(f.created_at)}</td>
                      <td><Badge code={f.status}>{f.status_display}</Badge></td>
                      {isCustomer && o.status === "published" && (
                        <td className="text-right whitespace-nowrap">
                          {f.status === "pending" && (
                            <CanDo trade action="decide">
                              <span className="inline-flex items-center gap-2">
                                <input
                                  className="field w-16 text-right"
                                  aria-label="Скільки рейсів прийняти"
                                  inputMode="numeric"
                                  value={acceptTrips[f.id] ?? String(Math.min(f.trips, freeTrips))}
                                  onChange={(e) => setAcceptTrips((s) => ({ ...s, [f.id]: e.target.value }))}
                                />
                                <button
                                  className="btn"
                                  disabled={action.busy}
                                  onClick={() => action.run(`offers/${f.id}/accept`, { trips: acceptTrips[f.id] ?? Math.min(f.trips, freeTrips) })}
                                >
                                  Прийняти
                                </button>
                              </span>
                            </CanDo>
                          )}
                        </td>
                      )}
                    </tr>
                    {reviewsOf === f.id && (
                      <tr>
                        <td colSpan={7} className="bg-neutral-50">
                          <CarrierReviewsList carrierId={f.carrier.id} limit={10} />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
              </div>
            ) : (
              <Empty>Пропозицій ще немає.</Empty>
            ))}

          {tab === "trips" && (trips.data ? <TripsTable trips={trips.data} showOrder={false} /> : <Loading error={trips.error} loading />)}
        </section>
      </div>
    </>
  );
}
