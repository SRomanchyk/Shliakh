"use client";

import Link from "next/link";
import { NAV } from "@/components/TopBar";
import Until, { isExpiring } from "@/components/Until";
import { useApi } from "@/lib/api";
import { fmtUah } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { Driver, Order, Tractor, Trailer, Trip } from "@/lib/types";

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

type Finance = { customer: { rows: { status: string }[]; totals: Record<string, number> } | null };

/** Сьогоднішня дата у форматі сервера (YYYY-MM-DD) за місцевим часом. */
function today(): string {
  const d = new Date();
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
  const isSite = company.is_shipper || company.is_consignee;

  // Лише те, що потрібно ролям компанії; решта запитів не робиться (null).
  const trips = useApi<Trip[]>("trips?status=planned,loading,in_transit,unloading");
  const orders = useApi<Order[]>(company.is_customer || isSite ? "orders" : null);
  const finance = useApi<Finance>(company.is_customer ? "finance" : null);
  const market = useApi<unknown[]>(company.is_carrier ? "market" : null);
  const tractors = useApi<Tractor[]>(company.is_carrier ? "tractors" : null);
  const trailers = useApi<Trailer[]>(company.is_carrier ? "trailers" : null);
  const drivers = useApi<Driver[]>(company.is_carrier ? "drivers" : null);

  const day = today();
  const t = trips.data;
  const count = (pred: (x: Trip) => boolean) => (t ? t.filter(pred).length : null);
  const orderById = new Map((orders.data ?? []).map((o) => [o.id, o]));
  const siteOf = (x: Trip) => orderById.get(x.order.id);

  const awaiting = finance.data?.customer?.rows.filter((r) => r.status === "awaiting").length ?? null;
  const expiring = company.is_carrier ? expiringDocs(tractors.data, trailers.data, drivers.data) : [];
  const fleetLoaded = tractors.data && trailers.data && drivers.data;

  const sections = NAV.filter((i) => i.ready && i.href !== "/cabinet" && i.show(company));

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
        {trips.error && <p role="alert" className="text-red-700">{trips.error.message}</p>}

        {company.is_customer && (
          <div>
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Замовник</h2>
            <div className="flex flex-wrap gap-3">
              <Stat
                label="Замовлення в роботі"
                value={orders.data ? orders.data.filter((o) => o.my_roles.includes("customer") && ORDER_IN_WORK.includes(o.status)).length : null}
                hint="чекають пропозицій, договору чи виконуються"
                href="/cabinet/orders"
              />
              <Stat label="Машини в дорозі" value={count((x) => ACTIVE.includes(x.status))} hint="завантаження, у дорозі, розвантаження" href="/cabinet/trips" />
              <Stat
                label="Потрібно зарезервувати"
                value={awaiting}
                hint={awaiting ? `рейсів на ${fmtUah(finance.data?.customer?.totals.awaiting)}` : "оплата рейсів"}
                href="/cabinet/finance"
                warn
              />
            </div>
          </div>
        )}

        {company.is_carrier && (
          <div>
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Перевізник</h2>
            <div className="flex flex-wrap gap-3">
              <Stat
                label="Рейси сьогодні"
                value={count((x) => x.carrier.id === company.id && x.date.slice(0, 10) === day)}
                hint="з датою завантаження сьогодні"
                href="/cabinet/trips"
              />
              <Stat label="У дорозі" value={count((x) => x.carrier.id === company.id && ACTIVE.includes(x.status))} href="/cabinet/trips" />
              <Stat label="Доступні замовлення" value={market.data ? market.data.length : null} hint="можна подати пропозицію" href="/cabinet/market" />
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
                  value={
                    t && orders.data
                      ? t.filter((x) => siteOf(x)?.shipper.id === company.id && (x.status === "loading" || (x.status === "planned" && x.date.slice(0, 10) === day))).length
                      : null
                  }
                  hint="заплановані на сьогодні й уже на місці"
                  href="/cabinet/trips"
                />
              )}
              {company.is_consignee && (
                <Stat
                  label="Машини до мене"
                  value={
                    t && orders.data
                      ? t.filter((x) => siteOf(x)?.consignee.id === company.id && (x.status === "in_transit" || x.status === "unloading")).length
                      : null
                  }
                  hint="у дорозі й на розвантаженні"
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
