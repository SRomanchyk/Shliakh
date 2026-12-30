"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { TripIdle } from "@/components/IdleTime";
import MapView, { type MapMarker } from "@/components/MapView";
import { TripCustomerReview } from "@/components/CustomerReviews";
import { TripReview } from "@/components/Reviews";
import ShareTracking from "@/components/ShareTracking";
import { TripFleetDocsCard } from "@/components/FleetDocs";
import { SiteReportList } from "@/components/SiteReports";
import TripActions from "@/components/TripActions";
import TripDisputes, { IncidentBanner } from "@/components/TripDisputes";
import TripChanges, { TtnMarks } from "@/components/TripChanges";
import TripInvoices from "@/components/TripInvoices";
import TripQueue from "@/components/TripQueue"; // черга (хвиля 2)
import TripCompensations from "@/components/TripCompensations";
import { Badge, ControlPanel, Field, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum, fmtT, fmtUah } from "@/lib/format";
import { CanDo, useAccess, useSession } from "@/lib/session";
import type { TripDetail } from "@/lib/types";
import { useAction } from "@/lib/useAction";

/** Вкладки картки рейсу: щоб не показувати все одразу. Дії, спори й етапи — завжди праворуч. */
type Tab = "route" | "ttn" | "idle" | "docs" | "reviews" | "log";

const STEPS: { status: string; label: string; at: keyof TripDetail }[] = [
  { status: "loading", label: "Прибув на завантаження", at: "arrived_loading_at" },
  { status: "in_transit", label: "Завантажено, виїхав", at: "departed_loading_at" },
  { status: "unloading", label: "Прибув на вивантаження", at: "arrived_unloading_at" },
  { status: "delivered", label: "Вивантажено", at: "delivered_at" },
];

function Company({ c }: { c: { name: string; code: string; address: string } }) {
  return (
    <>
      {c.name}
      <div className="text-[12px] text-quiet">код {c.code} · {c.address}</div>
    </>
  );
}

/** Картка рейсу = ТТН (розділ 5 структури) з трекінгом. */
export default function TripView() {
  const { id } = useParams<{ id: string }>();
  const { me } = useSession();
  const { seesMoney } = useAccess();
  const { data: t, error, loading, reload } = useApi<TripDetail>(`trips/${id}`);
  const cancel = useAction(reload);
  const [tab, setTab] = useState<Tab>("route");

  const markers = useMemo<MapMarker[]>(() => {
    if (!t) return [];
    const m: MapMarker[] = [
      { ...t.route.from, label: `Завантаження: ${t.route.from.name}`, kind: "loading" },
      { ...t.route.to, label: `Вивантаження: ${t.route.to.name}`, kind: "unloading" },
    ];
    if (t.position) m.push({ ...t.position, label: `${t.tractor.plate}, ${fmtDateTime(t.position.at)}`, kind: "truck" });
    return m;
  }, [t]);

  if (!t) {
    return (
      <>
        <ControlPanel crumbs={[{ label: "Рейси", href: "/cabinet/trips" }]} title="…" />
        <Loading error={error} loading={loading} />
      </>
    );
  }

  const ttn = t.ttn;
  const done = new Set(STEPS.filter((s) => t[s.at]).map((s) => s.status));

  return (
    <>
      <ControlPanel crumbs={[{ label: "Рейси", href: "/cabinet/trips" }]} title={`ТТН ${t.ttn_number}`}>
        <Badge code={t.status}>{t.status_display}</Badge>
        {t.disputes_open > 0 && <Badge code="dispute">{t.disputes_open > 1 ? `Спорів: ${t.disputes_open}` : "Спір"}</Badge>}
        {!!t.pending_changes && <span className="badge bg-amber-100 text-amber-900">запит на зміну</span>}
        {/* власний транспорт замовника */}
        {t.own_fleet && (
          <span className="badge bg-teal-50 text-teal-dark" title="Замовник везе своїм автопарком: договору-заявки, рахунків, акта, резерву й плати платформи немає">
            свій транспорт
          </span>
        )}
        <Link className="btn-secondary" href={`/cabinet/trips/${t.id}/ttn`}>ТТН для друку</Link>
        {t.status === "delivered" && !t.own_fleet && <Link className="btn-secondary" href={`/cabinet/trips/${t.id}/act`}>Акт приймання</Link>}
        {t.status === "planned" && me.memberships.some((m) => m.company.id === t.carrier.id) && (
          <CanDo hide action="trip_cancel">
            <button
              className="btn-secondary"
              disabled={cancel.busy}
              onClick={() => window.confirm(`Скасувати рейс ${t.ttn_number}?`) && cancel.run(`trips/${t.id}/cancel`)}
            >
              Скасувати рейс
            </button>
          </CanDo>
        )}
      </ControlPanel>
      {cancel.error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-800">{cancel.error}</p>}
      <IncidentBanner t={t} onDone={reload} />
      <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="tablist">
        {([
          ["route", "Маршрут"],
          ["ttn", "ТТН"],
          ["idle", "Простої й черга"],
          ["docs", seesMoney ? "Документи й оплата" : "Документи"],
          ["reviews", "Відгуки"],
          ["log", `Журнал ${t.events.length || ""}`],
        ] as [Tab, string][]).map(([key, label]) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`-mb-px shrink-0 border-b-2 px-3 whitespace-nowrap pointer-coarse:py-2.5 py-1.5 text-[13px] ${tab === key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Телефон і планшет: один стовпчик; спір і «Дії» (прибуття, вага, підпис) — нагорі, над картою.
          Бокова колонка тоді «розчиняється» (contents), і її блоки стають у загальний стовпчик. */}
      <div className="grid gap-3 p-3 sm:gap-4 sm:p-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="flex min-w-0 flex-col gap-3 sm:gap-4">
          {tab === "route" && (<>
          <section className="sheet">
            <div className="mb-3 flex flex-wrap items-baseline gap-x-6 gap-y-1">
              <h2 className="text-[15px] font-semibold">
                {t.route.from.name} → {t.route.to.name}
              </h2>
              <span className="text-quiet">
                <Link href={`/cabinet/orders/${t.order.id}`}>замовлення №{t.order.number}</Link> · {t.order.cargo_name}
                {t.route.distance_km && ` · ${t.route.distance_km} км`}
              </span>
            </div>
            <MapView markers={markers} track={t.track} route={t.route.road_path} />
            <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div>
                <div className="label">Очікуване прибуття</div>
                <div className="text-[15px] font-semibold">{t.delivered_at ? "доставлено" : t.incident ? <span className="text-red-700">інцидент з {fmtDateTime(t.incident.since)}</span> : t.eta ? fmtDateTime(t.eta) : "—"}</div>
              </div>
              <div>
                <div className="label">Залишилось</div>
                <div className="text-[15px] font-semibold">{t.remaining_km != null ? `${fmtNum(t.remaining_km, 0)} км` : "—"}</div>
              </div>
              <div>
                <div className="label">Остання позиція</div>
                <div>{t.position ? fmtDateTime(t.position.at) : <span className="text-quiet">видно лише під час рейсу</span>}</div>
              </div>
              <div>
                <div className="label">Вага: план / завант. / вивант.</div>
                <div>
                  {fmtNum(t.planned_t, 3)} / {fmtNum(t.loaded_t, 3)} / {fmtNum(t.unloaded_t, 3)} т
                </div>
                {t.shortage_t != null && t.shortage_t > 0 && <div className="text-[12px] text-amber-800">недостача {fmtT(t.shortage_t)}</div>}
              </div>
            </div>
          </section>

          {t.site_reports.length > 0 && <SiteReportList items={t.site_reports} />}
          <ShareTracking key={`share-${t.status}`} t={t} />
          </>)}

          {tab === "idle" && (<>
            <TripIdle idle={t.idle} />
            {/* Черга на точках: слот, № у черзі, простій від слоту (хвиля 2) */}
            <TripQueue key={`queue-${t.status}`} tripId={t.id} onChanged={reload} />
          </>)}

          {tab === "docs" && (<>
            {/* Документи ТЗ: результат перевірки й «Повідомити про невідповідність» */}
            <TripFleetDocsCard key={`docs-${t.tractor.plate}-${t.driver?.name ?? ""}`} tripId={t.id} />
            {seesMoney && <TripInvoices key={`inv-${t.status}`} tripId={t.id} />}
            {/* компенсації (задача 2.7): претензія й акт врегулювання за спором */}
            {seesMoney && <TripCompensations key={`comp-${t.disputes.map((d) => d.state).join()}`} tripId={t.id} />}
          </>)}

          {tab === "reviews" && (<>
            <TripReview key={`rev-${t.status}`} tripId={t.id} carrierTitle={t.carrier.title} />
            {/* відгук перевізника про замовника (хвиля 2) */}
            <TripCustomerReview key={`crev-${t.status}`} tripId={t.id} />
            {t.status !== "delivered" && <p className="sheet text-quiet">Відгуки залишають після доставки.</p>}
          </>)}

          {tab === "ttn" && (
          <section className="sheet">
            <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
              <h2 className="text-[13px] font-semibold text-plum">Товарно-транспортна накладна № {ttn.number}</h2>
              <span className="text-[12px] text-quiet">від {fmtDate(ttn.date)}</span>
              <span className={`badge ${t.ttn_fixed ? "bg-emerald-100 text-emerald-900" : "bg-neutral-200 text-neutral-700"}`}>
                {t.ttn_fixed ? "зафіксовано при виїзді" : "чернетка, з поточних даних"}
              </span>
            </div>
            <div className="grid gap-x-8 lg:grid-cols-2">
              <dl>
                <Field label="Замовник"><Company c={ttn.customer} /></Field>
                <Field label="Перевізник"><Company c={ttn.carrier} /></Field>
                <Field label="Вантажовідправник"><Company c={ttn.shipper} /></Field>
                <Field label="Вантажоодержувач"><Company c={ttn.consignee} /></Field>
                <Field label="Пункт навантаження">{ttn.loading_point}</Field>
                <Field label="Пункт розвантаження">{ttn.unloading_point}</Field>
              </dl>
              <dl>
                <Field label="Тягач">{ttn.vehicle.tractor}</Field>
                <Field label="Причіп">{ttn.vehicle.trailer}</Field>
                <Field label="Вид перевезень">{ttn.vehicle.transport_kind}</Field>
                <Field label="Водій">
                  {ttn.driver.name}
                  {/* Посвідчення — лише перевізнику; телефон — перевізнику й замовнику (хвиля Д-1) */}
                  {(t.driver?.license || t.driver?.phone) && (
                    <div className="text-[12px] text-quiet">
                      {[t.driver.license && `посвідчення ${t.driver.license}`, t.driver.phone].filter(Boolean).join(" · ")}
                    </div>
                  )}
                </Field>
                <Field label="Вантаж">{ttn.cargo.name}</Field>
                <Field label="Кількість">{ttn.cargo.quantity} {ttn.cargo.unit}</Field>
                <Field label="Ціна / сума">
                  {ttn.cargo.price_per_t ? `${ttn.cargo.price_per_t} грн/т · ${ttn.cargo.sum} грн` : ""}
                </Field>
                <Field label="Пакування">{ttn.cargo.packaging}</Field>
                <Field label="Супровідні документи">{ttn.cargo.accompanying_docs}</Field>
                <Field label="Страхування вантажу">
                  {t.insurance.insured ? (
                    <>
                      Застраховано{t.insurance.insured_sum != null && ` на ${fmtUah(t.insurance.insured_sum)}`}
                      <div className="text-[12px] text-quiet">{t.insurance.insurer}, поліс № {t.insurance.policy_number}</div>
                    </>
                  ) : (
                    <span className="text-quiet">не застраховано</span>
                  )}
                </Field>
                <Field label="Талони зважування">
                  {[t.loading_ticket && `завант. ${t.loading_ticket}`, t.unloading_ticket && `вивант. ${t.unloading_ticket}`]
                    .filter(Boolean)
                    .join(" · ")}
                </Field>
              </dl>
            </div>
            {t.damage_note && (
              <div className="mt-3 rounded border border-amber-200 bg-amber-50 px-3 py-2">
                <div className="label">Зауваження в акті приймання</div>
                <div className="whitespace-pre-line">{t.damage_note}</div>
              </div>
            )}
            <TtnMarks key={`marks-${t.tractor.plate}-${t.driver?.name ?? ""}`} tripId={t.id} />
            <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 border-t border-line pt-2 text-[12px]">
              <span className="label">Підписи е-ТТН:</span>
              {([
                ["Відправник", t.signed_shipper_at],
                ["Водій", t.signed_driver_at],
                ["Одержувач (і акт)", t.signed_consignee_at],
              ] as const).map(([who, at]) => (
                <span key={who} className={at ? "text-teal-dark" : "text-quiet"}>
                  {at ? "✓" : "○"} {who}{at ? ` ${fmtDateTime(at)}` : " — очікується"}
                </span>
              ))}
            </div>
            <p className="mt-1 text-[11px] text-quiet">Підпис поки імітація; справжній — через Вчасно ЕДО й Дія.Підпис після договорів.</p>
          </section>
          )}

          {tab === "log" && (
          <section className="sheet">
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Журнал рейсу</h2>
            {t.events.length === 0 ? (
              <p className="text-quiet">Подій ще немає.</p>
            ) : (
              <ul className="flex flex-col divide-y divide-line">
                {[...t.events].reverse().map((e) => (
                  <li key={e.id} className={`py-1.5 ${["accident", "breakdown"].includes(e.kind) ? "bg-red-50 px-1 font-semibold text-red-800" : ""}`}>
                    <div className="flex justify-between gap-2 text-[12px] text-quiet">
                      <span>{e.kind_display}{e.delay_min ? ` · +${e.delay_min} хв` : ""}{e.air_alert ? " · повітряна тривога" : ""}</span>
                      <span>{fmtDateTime(e.at)}</span>
                    </div>
                    <div>{e.note || e.kind_display}</div>
                    {e.has_photo && (
                      <a href={`/api/trip-events/${e.id}/photo/`} target="_blank" rel="noreferrer" className="text-[12px] text-teal underline">
                        фото
                      </a>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
          )}
        </div>

        <aside className="contents xl:flex xl:flex-col xl:gap-4">
          {t.disputes.length > 0 && (
            <div className="-order-2 xl:order-none">
              <TripDisputes t={t} onDone={reload} />
            </div>
          )}
          <div className="-order-1 empty:hidden xl:order-none">
            <TripActions t={t} onDone={reload} />
          </div>
          {/* Запити на зміну рейсу: заміна машини чи водія, скасування замовником (ПС-21) */}
          <div className="-order-1 empty:hidden xl:order-none">
            <TripChanges key={`chg-${t.status}-${t.tractor.plate}-${t.driver?.name ?? ""}`} tripId={t.id} onChanged={reload} />
          </div>
          <section className="sheet">
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Етапи</h2>
            <ol className="flex flex-col gap-2">
              {STEPS.map((s) => (
                <li key={s.status} className="flex items-start gap-2">
                  <span className={`mt-1 h-2.5 w-2.5 shrink-0 rounded-full ${done.has(s.status) ? "bg-teal" : "border border-edge bg-white"}`} />
                  <span className={done.has(s.status) ? "" : "text-quiet"}>
                    {s.label}
                    <span className="block text-[12px] text-quiet">{fmtDateTime(t[s.at] as string | null)}</span>
                  </span>
                </li>
              ))}
            </ol>
          </section>

        </aside>
      </div>
    </>
  );
}
