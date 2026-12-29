"use client";

import Link from "next/link";
import { NAV } from "@/components/TopBar";
import Until, { isExpiring } from "@/components/Until";
import { useApi, withParams } from "@/lib/api";
import { fmtUah } from "@/lib/format";
import { useAccess, useSession } from "@/lib/session";
import type { Driver, Tractor, Trailer, TripForecast } from "@/lib/types";

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[120px_minmax(0,1fr)] gap-2 py-1 sm:grid-cols-[180px_minmax(0,1fr)] sm:gap-3">
      <dt className="label pt-px">{label}</dt>
      <dd>{value || <span className="text-quiet">—</span>}</dd>
    </div>
  );
}

const LEVEL_STYLE = ["bg-neutral-200 text-neutral-700", "bg-amber-100 text-amber-900", "bg-teal-light text-teal-dark", "bg-teal text-white"];
const ACTIVE = ["loading", "in_transit", "unloading"];
const ORDER_IN_WORK = ["published", "contracting", "in_progress"];

type Finance = { customer: { counts: Record<string, number>; totals: Record<string, number> } | null };

/** Лише кількість записів за фільтром: сервер рахує сам, рядків не надсилає (limit=1). */
function useCount(path: string | null, params: Record<string, string | null> = {}) {
  const r = useApi<{ count: number }>(path ? withParams(path, { ...params, limit: "1" }) : null);
  return { value: r.data?.count ?? null, error: r.error };
}

/** Сьогоднішня дата у форматі сервера (YYYY-MM-DD) за місцевим часом. */
function today(offsetDays = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Плитка з цифрою, що веде в розділ. null — дані ще вантажаться. */
function Stat({ label, value, hint, href, warn }: { label: string; value: number | null; hint?: string; href: string; warn?: boolean }) {
  return (
    <Link href={href} className="sheet block min-w-36 flex-1 p-3 text-neutral-900 hover:border-teal hover:text-neutral-900">
      <div className="text-[12px] text-quiet">{label}</div>
      <div className={`text-[20px] font-semibold tabular-nums ${warn && value ? "text-amber-800" : ""}`}>{value ?? "…"}</div>
      {hint && <div className="text-[11px] text-quiet">{hint}</div>}
    </Link>
  );
}

/** Документ автопарку, строк якого спливає (для списку на огляді). */
type Expiring = { key: string; what: string; doc: string; date: string };

function expiringDocs(tractors: Tractor[] | null, trailers: Trailer[] | null, drivers: Driver[] | null): Expiring[] {
  const out: Expiring[] = [];
  for (const [list, noun] of [[tractors, "Тягач"], [trailers, "Причіп"]] as const) {
    for (const v of list ?? []) {
      if (v.is_active && isExpiring(v.ownership_valid_to)) {
        out.push({ key: `${noun}${v.id}`, what: `${noun} ${v.plate}`, doc: "право користування", date: v.ownership_valid_to! });
      }
    }
  }
  for (const d of drivers ?? []) {
    if (!d.is_active) continue;
    if (isExpiring(d.license_valid_to)) out.push({ key: `l${d.id}`, what: d.full_name, doc: "посвідчення водія", date: d.license_valid_to });
    if (isExpiring(d.medical_valid_to)) out.push({ key: `m${d.id}`, what: d.full_name, doc: "медична довідка", date: d.medical_valid_to! });
  }
  return out.sort((a, b) => a.date.localeCompare(b.date));
}

/** Огляд: головне для ролі компанії одним поглядом, рівень акредитації й профіль (С-1). */
export default function OverviewView() {
  const { company, membership } = useSession();
  const { can, seesMoney } = useAccess();
  const isSite = company.is_shipper || company.is_consignee;

  // Лише те, що потрібно ролям компанії; решта запитів не робиться (null).
  // Цифри — з лічильників сервера: у сезон рейсів тисячі, тягнути їх усі на огляд не треба.
  const day = today();
  const active = ACTIVE.join(",");
  const onRoad = useCount("trips", { status: active });
  const ordersInWork = useCount(company.is_customer ? "orders" : null, { role: "customer", status: ORDER_IN_WORK.join(",") });
  const finance = useApi<Finance>(company.is_customer && seesMoney ? "finance?side=customer&limit=1" : null);
  const market = useCount(company.is_carrier ? "market" : null);
  const carrierToday = useCount(company.is_carrier ? "trips" : null, {
    role: "carrier", status: `planned,${active}`, date_from: day, date_to: day,
  });
  const carrierOnRoad = useCount(company.is_carrier ? "trips" : null, { role: "carrier", status: active });
  const shipperLoading = useCount(company.is_shipper ? "trips" : null, { role: "shipper", status: "loading" });
  const shipperToday = useCount(company.is_shipper ? "trips" : null, { role: "shipper", status: "planned", date_from: day, date_to: day });
  const toMe = useCount(company.is_consignee ? "trips" : null, { role: "consignee", status: "in_transit,unloading" });
  // Склад одержувача бачить заплановані машини лише кількістю, без номерів (хвиля Д-1)
  const forecast = useApi<TripForecast[]>(company.is_consignee ? "trips/forecast" : null);
  const forecastOn = (d: string) => (forecast.data ? forecast.data.filter((r) => r.date === d).reduce((n, r) => n + r.trips, 0) : null);
  const tomorrow = today(1);
  const tractors = useApi<Tractor[]>(company.is_carrier ? "tractors" : null);
  const trailers = useApi<Trailer[]>(company.is_carrier ? "trailers" : null);
  const drivers = useApi<Driver[]>(company.is_carrier ? "drivers" : null);

  const sum = (a: number | null, b: number | null) => (a === null || b === null ? null : a + b);
  const awaiting = finance.data ? (finance.data.customer?.counts.awaiting ?? 0) : null;
  const expiring = company.is_carrier ? expiringDocs(tractors.data, trailers.data, drivers.data) : [];
  const fleetLoaded = tractors.data && trailers.data && drivers.data;

  const sections = NAV.filter((i) => i.ready && i.href !== "/cabinet" && i.show(company) && (!i.perm || can(i.perm)));

  return (
    <>
      <div className="control-panel">
        <h1 className="text-[15px] font-semibold">{company.title}</h1>
        <span className={`badge ${LEVEL_STYLE[company.accreditation] ?? LEVEL_STYLE[0]}`}>{company.accreditation_display}</span>
        <span className="text-[12px] text-quiet">ролі: {company.roles.join(", ")}</span>
      </div>

      {company.accreditation === 0 && (
        <p className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-amber-900">
          Компанія ще не акредитована. Заповнюйте дані, автопарк, точки й колег уже зараз, а публікувати замовлення,
          подавати пропозиції й підписувати договори можна з рівня 1.{" "}
          <Link href="/cabinet/company">Завантажте документи в розділі «Компанія»</Link> — оператор платформи їх перевірить.
        </p>
      )}

      <div className="flex flex-col gap-4 p-3 sm:p-4">
        {onRoad.error && <p role="alert" className="text-red-700">{onRoad.error.message}</p>}

        {company.is_customer && (
          <div>
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Замовник</h2>
            <div className="flex flex-wrap gap-3">
              <Stat
                label="Замовлення в роботі"
                value={ordersInWork.value}
                hint="чекають пропозицій, договору чи виконуються"
                href="/cabinet/orders"
              />
              <Stat label="Машини в дорозі" value={onRoad.value} hint="завантаження, у дорозі, розвантаження" href="/cabinet/trips" />
              {seesMoney && (
                <Stat
                  label="Потрібно зарезервувати"
                  value={awaiting}
                  hint={awaiting ? `рейсів на ${fmtUah(finance.data?.customer?.totals.awaiting)}` : "оплата рейсів"}
                  href="/cabinet/finance"
                  warn
                />
              )}
            </div>
          </div>
        )}

        {company.is_carrier && (
          <div>
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Перевізник</h2>
            <div className="flex flex-wrap gap-3">
              <Stat
                label="Рейси сьогодні"
                value={carrierToday.value}
                hint="з датою завантаження сьогодні"
                href="/cabinet/trips"
              />
              <Stat label="У дорозі" value={carrierOnRoad.value} href="/cabinet/trips" />
              <Stat label="Доступні замовлення" value={market.value} hint="можна подати пропозицію" href="/cabinet/market" />
              <Stat
                label="Документи автопарку"
                value={fleetLoaded ? expiring.length : null}
                hint="строк спливає за 30 днів або минув"
                href="/cabinet/fleet"
                warn
              />
            </div>
            {expiring.length > 0 && (
              <ul className="sheet mt-3 flex flex-col divide-y divide-line py-1">
                {expiring.slice(0, 6).map((e) => (
                  <li key={e.key} className="flex flex-wrap gap-x-3 py-1">
                    <span className="font-semibold">{e.what}</span>
                    <span className="text-quiet">{e.doc}</span>
                    <span className="ml-auto"><Until date={e.date} /></span>
                  </li>
                ))}
                {expiring.length > 6 && (
                  <li className="py-1 text-[12px]"><Link href="/cabinet/fleet">ще {expiring.length - 6} — усі в «Автопарку»</Link></li>
                )}
              </ul>
            )}
          </div>
        )}

        {isSite && (
          <div>
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Мої точки</h2>
            <div className="flex flex-wrap gap-3">
              {company.is_shipper && (
                <Stat
                  label="На завантаження сьогодні"
                  value={sum(shipperLoading.value, shipperToday.value)}
                  hint="заплановані на сьогодні й уже на місці"
                  href="/cabinet/trips"
                />
              )}
              {company.is_consignee && (
                <Stat
                  label="Машини до мене"
                  value={toMe.value}
                  hint="у дорозі й на розвантаженні"
                  href="/cabinet/trips"
                />
              )}
              {company.is_consignee && (
                <Stat
                  label="Прогноз до мене: сьогодні / завтра"
                  value={forecastOn(day)}
                  hint={`ще не завантажені; завтра — ${forecastOn(tomorrow) ?? "…"}. Номери з'являться після завантаження`}
                  href="/cabinet/trips"
                />
              )}
            </div>
          </div>
        )}

        <div className="grid gap-4 lg:grid-cols-2">
          <section className="sheet">
            <div className="mb-2 flex items-center gap-2">
              <h2 className="text-[13px] font-semibold text-plum">Реквізити</h2>
              <Link className="ml-auto text-[12px]" href="/cabinet/company">Змінити й документи →</Link>
            </div>
            <dl>
              <Row label={company.code.length === 10 ? "РНОКПП" : "Код ЄДРПОУ"} value={company.code} />
              <Row label="Платник ПДВ" value={company.is_vat_payer ? `так, ІПН ${company.vat_number}` : "ні"} />
              <Row label="Юридична адреса" value={company.legal_address} />
              <Row label="Телефон / e-mail" value={[company.phone, company.email].filter(Boolean).join(" · ")} />
              <Row label="Рахунок IBAN" value={<span className="tabular-nums">{company.iban}</span>} />
              <Row label="Банк" value={company.bank_name} />
            </dl>
          </section>

          <section className="sheet">
            <div className="mb-2 flex items-center gap-2">
              <h2 className="text-[13px] font-semibold text-plum">Ви в компанії</h2>
              <Link className="ml-auto text-[12px]" href="/cabinet/team">Колеги →</Link>
            </div>
            <dl>
              <Row label="Посада" value={membership.position_display} />
              <Row label="Адміністратор компанії" value={membership.is_admin ? "так — запрошуєте й вимикаєте колег" : "ні"} />
              <Row label="Рівень акредитації" value={company.accreditation_display} />
            </dl>
            <h3 className="mt-3 mb-1 text-[12px] font-semibold text-neutral-700">Розділи</h3>
            <div className="flex flex-wrap gap-2">
              {sections.map((i) => (
                <Link key={i.href} href={i.href} className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3">{i.label}</Link>
              ))}
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
