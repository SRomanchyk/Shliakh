"use client";

import { useState } from "react";
import { idleTerms } from "@/components/IdleTime";
import { loadingWindow } from "@/components/LoadingWindow";
import { CustomerRatingLine, CustomerReviewsList } from "@/components/CustomerReviews";
import { MapsLink, VerifiedBadge } from "@/components/PointBits";
import { Field, Loading } from "@/components/ui";
import { fmtDate, fmtNum, fmtPeriod } from "@/lib/format";
import { useAction } from "@/lib/useAction";
import type { MarketDetail, MarketPin, PointBrief } from "@/lib/types";
import { Budget, MyOffers, OfferButton, OfferForm, pinPrice } from "./MarketBits";
import type { MarketPointInfo } from "@/lib/types";

/** Точка маршруту: назва з позначкою перевірки, тип і адреса одним рядком (адреса вже містить населений
 * пункт, тож окремо його не повторюємо), години, примітки й посилання на Google Maps. */
function PointBlock({ title, p, info, note }: { title: string; p: PointBrief; info: MarketPointInfo; note: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="label">{title}</span>
      <span className="font-semibold">
        {p.name} <VerifiedBadge verified={p.verified} />
      </span>
      <span className="text-[12px] text-quiet">{info.kind_display} · {p.address || info.settlement}</span>
      {p.hours && <span className="text-[12px]">Години роботи: {p.hours}</span>}
      {info.entrance_note && <span className="text-[12px]">Для водіїв: {info.entrance_note}</span>}
      {note && <span className="text-[12px]">До цього замовлення: {note}</span>}
      <MapsLink lat={p.lat} lng={p.lng} />
    </div>
  );
}

/** Відстань: дорогами (сервіс маршрутів або оцінка замовника) і по прямій — одним рядком. */
function Distance({ o }: { o: MarketDetail }) {
  const straight = `${fmtNum(o.straight_km, 0)} км по прямій`;
  if (o.road_km != null) return <span><b>{fmtNum(o.road_km, 0)} км</b> дорогами <span className="text-quiet">· {straight}</span></span>;
  if (o.distance_km) return <span><b>≈ {o.distance_km} км</b> дорогами <span className="text-quiet">(за замовником) · {straight}</span></span>;
  return <span><b>{fmtNum(o.straight_km, 0)} км</b> по прямій</span>;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-2 border-t border-line pt-2">
      <h3 className="text-[12px] font-semibold tracking-wide text-quiet uppercase">{title}</h3>
      {children}
    </div>
  );
}

/** Рейтинг замовника за відгуками перевізників і кілька останніх відгуків (за запитом). */
function CustomerRatingBlock({ customerId, info }: { customerId: number; info: MarketDetail["customer_info"] }) {
  const [open, setOpen] = useState(false);
  if (!info.reviews_visible || !info.rating) {
    return <div className="text-[12px] text-quiet">Рейтинг замовників бачать акредитовані перевізники.</div>;
  }
  return (
    <div>
      <CustomerRatingLine rating={info.rating} />
      {info.rating.count > 0 && (
        <button type="button" className="text-[12px] text-teal underline" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? "Сховати відгуки" : "Відгуки перевізників"}
        </button>
      )}
      {open && <div className="mt-1"><CustomerReviewsList customerId={customerId} limit={5} /></div>}
    </div>
  );
}

/** Панель угоди з карти: усе, щоб вирішити «підходить чи ні», і подача пропозиції (наявний процес). */
export function MarketDetailPanel({
  detail,
  error,
  loading,
  onClose,
  onChanged,
}: {
  detail: MarketDetail | null;
  error: { message: string } | null;
  loading: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [formOpen, setFormOpen] = useState(false);
  const withdraw = useAction(onChanged);
  const o = detail;
  return (
    <section className="flex flex-col gap-3 p-3 text-[13px]" aria-label="Деталі замовлення">
      <div className="flex items-start gap-2">
        <h2 className="min-w-0 flex-1 text-[15px] font-semibold">
          {o ? <>№{o.number} · {o.cargo_name}</> : "Замовлення"}
        </h2>
        <button type="button" className="btn-secondary" aria-label="Закрити" onClick={onClose}>✕</button>
      </div>
      <Loading error={error} loading={loading && !o} />
      {o && (
        <>
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="text-[17px] font-semibold"><Budget o={o} /></span>
            <span className="text-[12px] text-quiet">{o.rate_unit_display.toLowerCase()}, з ПДВ</span>
          </div>
          <dl>
            <Field label="Вантаж">{o.cargo_name}, {o.packaging.toLowerCase()}</Field>
            <Field label="Обсяг">
              {fmtNum(o.total_t, 2)} т · {o.planned_trips} рейсів по {fmtNum(o.trip_t, 2)} т · вільно <b>{o.free_trips}</b>
            </Field>
            <Field label="Завантаження">{loadingWindow(o)}</Field>
            <Field label="Кузов">{o.body_display}{o.temperature && `, ${o.temperature}`}</Field>
            <Field label="Простій">{idleTerms(o)}</Field>
            {o.accompanying_docs && <Field label="Документи">{o.accompanying_docs}</Field>}
          </dl>

          <Section title="Маршрут">
            <PointBlock title="Завантаження" p={o.loading_point} info={o.loading_info} note={o.loading_point_note} />
            <PointBlock title="Вивантаження" p={o.unloading_point} info={o.unloading_info} note={o.unloading_point_note} />
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <Distance o={o} />
              <a href={o.route_url} target="_blank" rel="noreferrer" className="btn-secondary">Маршрут у Google Maps ↗</a>
            </div>
          </Section>

          <Section title="Замовник">
            <div>
              <div className="font-semibold">{o.customer.title}</div>
              <div className="text-[12px] text-quiet">
                {o.customer_info.accreditation_display}
                {o.customer_info.since && ` · на платформі з ${fmtDate(o.customer_info.since)}`}
              </div>
              <div className="text-[12px]">
                Виконаних замовлень: {o.customer_info.orders_completed} · доставлених рейсів: {o.customer_info.trips_delivered}
              </div>
              <CustomerRatingBlock customerId={o.customer.id} info={o.customer_info} />
            </div>
          </Section>

          <dl className="border-t border-line pt-2">
            <Field label="Відправник">{o.shipper.title}</Field>
            <Field label="Одержувач">{o.consignee.title}</Field>
            {o.notes && <Field label="Примітки">{o.notes}</Field>}
            {o.my_offers.length > 0 && <Field label="Моя пропозиція"><MyOffers o={o} /></Field>}
          </dl>
          {formOpen && !o.my_offers.some((f) => f.status === "pending") && (
            <div className="-mx-3"><OfferForm order={o} onDone={() => { setFormOpen(false); onChanged(); }} /></div>
          )}
          {/* Дія завжди на виду внизу панелі: кнопка «Запропонувати» або підказка, хто може подати пропозицію */}
          <div className="sticky bottom-0 -mx-3 -mb-3 flex flex-col items-end gap-1 border-t border-line bg-white px-3 py-2">
            {withdraw.error && <p role="alert" className="text-[12px] text-red-700">{withdraw.error}</p>}
            <OfferButton o={o} isOpen={formOpen} onToggle={() => setFormOpen((v) => !v)}
              onWithdraw={(id) => withdraw.run(`offers/${id}/withdraw`)} busy={withdraw.busy} />
          </div>
        </>
      )}
    </section>
  );
}

/** Кілька замовлень з однієї точки: вибрати одне. */
export function MarketGroupList({
  pins,
  onSelect,
  onClose,
}: {
  pins: MarketPin[];
  onSelect: (id: number) => void;
  onClose: () => void;
}) {
  return (
    <section className="flex flex-col gap-2 p-3 text-[13px]" aria-label="Замовлення з цієї точки">
      <div className="flex items-center gap-2">
        <h2 className="flex-1 text-[15px] font-semibold">Замовлень тут: {pins.length}</h2>
        <button type="button" className="btn-secondary" aria-label="Закрити" onClick={onClose}>✕</button>
      </div>
      <ul className="divide-y divide-line">
        {pins.map((p) => (
          <li key={p.id}>
            <button type="button" className="flex w-full items-baseline gap-2 py-2 text-left hover:bg-neutral-50" onClick={() => onSelect(p.id)}>
              <span className="font-semibold">№{p.number}</span>
              <span className="min-w-0 flex-1 truncate">{p.cargo}</span>
              <span className="text-[12px] whitespace-nowrap text-quiet">{fmtPeriod(p.date_from, p.date_to)}</span>
              <span className="whitespace-nowrap">
                {p.price != null ? pinPrice(p.price, p.unit) : <span className="text-quiet">запит цін</span>}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
