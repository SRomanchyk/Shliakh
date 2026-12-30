import { idleTerms } from "@/components/IdleTime";
import { cancelTerms } from "@/components/TripChanges";
import { Field } from "@/components/ui";
import { fmtDateTime, fmtNum, fmtPeriod, fmtUah } from "@/lib/format";
import type { SharedOrder, SharedPoint } from "@/lib/types";

const unit = (o: SharedOrder["order"]) => (o.rate_unit === "per_t" ? "грн/т" : "грн/рейс");

function Point({ p }: { p: SharedPoint }) {
  return (
    <>
      <span className="font-semibold">{p.name}</span>
      <span className="block text-[12px] text-quiet">{[p.kind_display, p.settlement].filter(Boolean).join(" · ")}</span>
    </>
  );
}

/** Сума особистого посилання: ставка × обсяг (за тонну) або × рейси (за рейс). */
function offerTotal(d: SharedOrder): number | null {
  if (!d.offer) return null;
  return d.order.rate_unit === "per_t" ? d.offer.rate * d.offer.volume_t : d.offer.rate * d.offer.trips;
}

/** Замовлення за посиланням: маршрут, дати, вантаж, обсяг, кузов, ставка й замовник.
 *  Лише те, що сервер віддає без входу: без телефонів, приміток для водіїв і внутрішніх даних. */
export default function SharedOrderCard({ d }: { d: SharedOrder }) {
  const o = d.order;
  const distance = o.distance_km ? `≈ ${o.distance_km} км дорогами` : `${fmtNum(o.straight_km, 0)} км по прямій`;
  const total = offerTotal(d);
  return (
    <section className="sheet flex flex-col gap-3 text-[13px]">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h1 className="text-[17px] font-semibold">№{o.number} · {o.cargo_name}</h1>
        <span className="text-[12px] text-quiet">замовник {o.customer} · {o.customer_accreditation.toLowerCase()}</span>
      </div>

      {d.offer ? (
        <div className="rounded border border-teal/40 bg-teal-light/40 p-3">
          <div className="text-[12px] text-quiet">Особиста пропозиція замовника</div>
          <div className="text-[19px] font-semibold">
            {fmtNum(d.offer.rate)} {unit(o)} <span className="text-[13px] font-normal text-quiet">з ПДВ</span>
          </div>
          <div>
            {d.offer.trips} рейс(ів) по {fmtNum(o.trip_t)} т — {fmtNum(d.offer.volume_t)} т
            {total != null && <> · разом ≈ {fmtUah(total)}</>}
          </div>
          <div className="text-[12px] text-quiet">
            Діє до {fmtDateTime(d.offer.expires_at, true)}
            {d.offer.company_code && <> · лише для компанії з кодом ЄДРПОУ {d.offer.company_code}</>}
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-baseline gap-x-3">
          <span className="text-[19px] font-semibold">
            {o.budget_rate ? `${fmtNum(o.budget_rate)} ${unit(o)}` : "Запит цін"}
          </span>
          <span className="text-[12px] text-quiet">
            {o.budget_rate ? `бюджет замовника, ${o.rate_unit_display.toLowerCase()}, з ПДВ` : `ставку ${o.rate_unit_display.toLowerCase()} пропонує перевізник`}
          </span>
        </div>
      )}

      <dl>
        <Field label="Завантаження"><Point p={o.loading} /></Field>
        <Field label="Вивантаження"><Point p={o.unloading} /></Field>
        <Field label="Відстань">{distance}</Field>
        <Field label="Дати завантаження">{fmtPeriod(o.date_from, o.date_to)}</Field>
        <Field label="Вантаж">{o.cargo_name} ({o.cargo_type}), {o.packaging.toLowerCase()}</Field>
        <Field label="Обсяг">
          {fmtNum(o.total_t)} т · {o.planned_trips} рейсів по {fmtNum(o.trip_t)} т · вільно <b>{o.free_trips}</b>
        </Field>
        <Field label="Кузов">{o.body_display}{o.temperature && `, ${o.temperature}`}</Field>
        <Field label="Простій">{idleTerms(o)}</Field>
        <Field label="Скасування рейсу">{cancelTerms(o.idle_run_percent)}</Field>
      </dl>
    </section>
  );
}
