"use client";

import Link from "next/link";
import { useState } from "react";
import { Bars, HeatTable, StatTile, TopBars, type BarItem } from "@/components/Charts";
import ExcelLink from "@/components/ExcelLink";
import Until from "@/components/Until";
import { ControlPanel, DateRange, Empty, Loading, ProgressBar } from "@/components/ui";
import { useApi, withParams } from "@/lib/api";
import { fmtDate, fmtNum, fmtT, fmtUah } from "@/lib/format";
import { useSession } from "@/lib/session";
import type { AnalyticsRole, CarrierAnalytics, Company, CustomerAnalytics, SiteAnalytics } from "@/lib/types";

// --- Період ---------------------------------------------------------------------------------------

type Mode = "week" | "month" | "season" | "custom";
const MODES: { key: Mode; label: string }[] = [
  { key: "week", label: "Тиждень" },
  { key: "month", label: "Місяць" },
  { key: "season", label: "Сезон" },
  { key: "custom", label: "Свої дати" },
];

const two = (n: number) => String(n).padStart(2, "0");
const iso = (d: Date) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);

/** Тиждень і місяць — останні 7 і 30 днів до сьогодні; сезон — липень–жовтень поточного року
 *  (до липня — минулого сезону, щоб не показувати порожній майбутній). */
function rangeOf(mode: Exclude<Mode, "custom">): { from: string; to: string } {
  const today = new Date();
  if (mode === "week") return { from: iso(addDays(today, -6)), to: iso(today) };
  if (mode === "month") return { from: iso(addDays(today, -29)), to: iso(today) };
  const year = today.getMonth() >= 6 ? today.getFullYear() : today.getFullYear() - 1;
  return { from: `${year}-07-01`, to: `${year}-10-31` };
}

/** Усі дні періоду; довгий період (понад 62 дні) — тижнями, щоб стовпчики лишалися читабельними. */
type Bucket = { key: string; label: string; from: string; to: string; dates: string[] };
function buckets(from: string, to: string): Bucket[] {
  const start = new Date(`${from}T00:00:00`);
  const end = new Date(`${to}T00:00:00`);
  const days: string[] = [];
  for (let d = start; d <= end && days.length < 500; d = addDays(d, 1)) days.push(iso(d));
  if (days.length <= 62) return days.map((d) => ({ key: d, label: fmtDate(d, false), from: d, to: d, dates: [d] }));
  const out: Bucket[] = [];
  for (let i = 0; i < days.length; i += 7) {
    const part = days.slice(i, i + 7);
    out.push({ key: part[0], label: fmtDate(part[0], false), from: part[0], to: part[part.length - 1], dates: part });
  }
  return out;
}

function series<R extends { date: string }>(rows: R[], from: string, to: string, value: (r: R) => number, href: (b: Bucket) => string): BarItem[] {
  const byDate = new Map(rows.map((r) => [r.date, value(r)]));
  return buckets(from, to).map((b) => ({
    key: b.key,
    label: b.label,
    value: b.dates.reduce((s, d) => s + (byDate.get(d) ?? 0), 0),
    href: href(b),
    title: b.from === b.to ? fmtDate(b.from) : `${fmtDate(b.from, false)}–${fmtDate(b.to)}`,
  }));
}

// --- Формати й посилання --------------------------------------------------------------------------

const hrs = (v: number | null | undefined) => (v == null ? "—" : `${fmtNum(v, 1)} год`);
const pct = (v: number | null | undefined) => (v == null ? "—" : `${fmtNum(v, 1)} %`);
const cnt = (v: number | null | undefined) => fmtNum(v ?? 0, 0);

type TripParams = { tab?: string; role?: string; q?: string; order?: number; date_from?: string; date_to?: string };
/** Посилання на «Рейси» з фільтром (TripsView читає tab, role, q, order і дати з адреси). */
const tripsHref = (p: TripParams) => withParams("/cabinet/trips", p);

const ROLE_LABEL: Record<AnalyticsRole, string> = {
  customer: "Замовник",
  carrier: "Перевізник",
  shipper: "Відправник (завантаження)",
  consignee: "Одержувач (вивантаження)",
};

function rolesOf(c: Company): AnalyticsRole[] {
  const out: AnalyticsRole[] = [];
  if (c.is_customer) out.push("customer");
  if (c.is_carrier) out.push("carrier");
  if (c.is_shipper) out.push("shipper");
  if (c.is_consignee) out.push("consignee");
  return out;
}

/** Блок дашборду: заголовок, кнопка Excel для цієї таблиці, вміст. */
function Card({ title, hint, excel, children, wide }: { title: string; hint?: string; excel?: Record<string, string>; children: React.ReactNode; wide?: boolean }) {
  return (
    <section className={`sheet min-w-0 p-3 ${wide ? "lg:col-span-2" : ""}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="text-[13px] font-semibold text-plum">{title}</h2>
        {excel && <span className="ml-auto"><ExcelLink report="analytics" params={excel} /></span>}
      </div>
      {hint && <p className="-mt-1 mb-2 text-[11px] text-quiet">{hint}</p>}
      {children}
    </section>
  );
}

function Tiles({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap">{children}</div>;
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">{children}</div>;
}

// --- Замовник -------------------------------------------------------------------------------------

function CustomerBoard({ d }: { d: CustomerAnalytics }) {
  const s = d.summary;
  const p = { date_from: d.date_from, date_to: d.date_to };
  const ex = (section: string) => ({ role: "customer", section, ...p });
  const t = (extra: TripParams) => tripsHref({ role: "customer", ...p, ...extra });
  return (
    <div className="flex flex-col gap-3">
      <Tiles>
        <StatTile label="Рейсів за період" value={cnt(s.trips)} hint={s.own_fleet_trips ? `з них своїм транспортом: ${s.own_fleet_trips}` : undefined} href={t({ tab: "all" })} />
        <StatTile label="Перевезено" value={fmtT(s.tonnes)} hint={`доставлено рейсів: ${s.delivered}`} href={t({ tab: "delivered" })} />
        {d.money && <StatTile label="Фрахт" value={fmtUah(s.freight)} hint={`у середньому ${s.rate_per_t == null ? "—" : fmtUah(s.rate_per_t)} за тонну`} href={t({ tab: "all" })} />}
        <StatTile
          label="Недостача"
          value={fmtT(s.shortage_t)}
          hint={`понад норму: ${fmtT(s.shortage_over_t)} у ${s.shortage_trips} рейс.${d.money ? ` · ${fmtUah(s.shortage_uah)}` : ""}`}
          href={t({ tab: "delivered" })}
          warn={s.shortage_trips > 0}
        />
        <StatTile label="Простої понад норму" value={hrs(s.idle_hours)} hint={d.money ? fmtUah(s.idle_uah) : undefined} href={t({ tab: "all" })} />
        <StatTile
          label="Зарезервовано / ні"
          value={`${s.reserved_trips} / ${s.not_reserved_trips}`}
          hint={d.money ? `${fmtUah(s.reserved_uah)} · бракує ≈ ${fmtUah(s.not_reserved_uah)}` : "рейсів за підписаними договорами"}
          href={d.money ? "/cabinet/finance" : undefined}
          warn={s.not_reserved_trips > 0}
        />
      </Tiles>
      <Grid>
        <Card title="Перевезено тонн за днями" hint="Доставлені рейси за вагою з талона вивантаження, за датою рейсу." excel={ex("by_day")} wide>
          <Bars
            items={series(d.sections.by_day, d.date_from, d.date_to, (r) => r.tonnes, (b) => t({ tab: "delivered", date_from: b.from, date_to: b.to }))}
            format={fmtT}
            trend
          />
        </Card>
        <Card title="План проти факту по замовленнях" hint="Замовлення, період яких перетинається з обраним; факт — доставлені тонни за весь час." excel={ex("orders")} wide>
          {d.sections.orders.length ? (
            <div className="overflow-x-auto">
              <table className="list">
                <thead>
                  <tr>
                    <th>Замовлення</th><th>Маршрут</th><th className="num">План</th><th className="num">Факт</th><th>Виконано</th><th className="num">Рейси</th>
                  </tr>
                </thead>
                <tbody>
                  {d.sections.orders.map((o) => (
                    <tr key={o.order_id}>
                      <td><Link href={`/cabinet/orders/${o.order_id}`}>№ {o.number}</Link> <span className="text-quiet">{o.cargo}</span></td>
                      <td>{o.route}<div className="text-[11px] text-quiet">{o.status}</div></td>
                      <td className="num">{fmtT(o.plan_t)}</td>
                      <td className="num">{fmtT(o.fact_t)}</td>
                      <td className="min-w-28"><ProgressBar percent={o.percent ?? 0} /><span className="text-[11px] text-quiet">{pct(o.percent)}</span></td>
                      <td className="num"><Link href={tripsHref({ order: o.order_id, tab: "all" })}>{o.trips_done} з {o.trips_assigned}</Link></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>Замовлень за період немає.</Empty>
          )}
        </Card>
        {d.money && (
          <Card title="Фрахт і середня ставка по маршрутах" hint="Середня ставка — фрахт ÷ тонни (для ставки за рейс теж)." excel={ex("routes")}>
            <TopBars
              items={d.sections.routes.map((r) => ({
                key: r.route,
                label: r.route,
                value: r.freight,
                text: fmtUah(r.freight),
                sub: `${r.trips} рейс. · ${fmtT(r.tonnes)} · ${r.rate_per_t == null ? "—" : fmtUah(r.rate_per_t)}/т`,
              }))}
            />
          </Card>
        )}
        <Card title="Простої понад норму" excel={ex("idle")}>
          <TopBars
            tone="plum"
            items={d.sections.idle.map((r) => ({
              key: r.side,
              label: r.side,
              value: r.hours,
              text: hrs(r.hours),
              sub: d.money ? fmtUah(r.amount) : undefined,
            }))}
          />
        </Card>
        <Card
          title="Рейтинг перевізників"
          hint="Вчасно — прибув на завантаження не пізніше дня рейсу й до кінця вікна завантаження; недостача — за талонами."
          excel={ex("carriers")}
          wide
        >
          {d.sections.carriers.length ? (
            <div className="overflow-x-auto">
              <table className="list">
                <thead>
                  <tr>
                    <th>Перевізник</th><th className="num">Рейсів</th><th className="num">Вчасно</th><th className="num">Недостача</th>
                    <th className="num">Понад норму</th><th className="num">Оцінка вчасності</th>
                  </tr>
                </thead>
                <tbody>
                  {d.sections.carriers.map((c) => (
                    <tr key={c.carrier_id}>
                      <td><Link href={t({ q: c.carrier, tab: "all" })}>{c.carrier}</Link></td>
                      <td className="num">{c.trips}</td>
                      <td className="num" title={`прибуло ${c.arrived}`}>{pct(c.on_time_pct)}</td>
                      <td className="num">{fmtT(c.shortage_t)}</td>
                      <td className="num">{c.over_trips ? <span className="font-semibold text-amber-800">{c.over_trips}</span> : 0}</td>
                      <td className="num">{c.punctuality_mark == null ? "—" : `${fmtNum(c.punctuality_mark, 1)} з 5`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>Рейсів перевізників за період немає.</Empty>
          )}
        </Card>
      </Grid>
    </div>
  );
}

// --- Перевізник -----------------------------------------------------------------------------------

type CarrierMetric = "trips" | "tonnes" | "freight";

function CarrierBoard({ d }: { d: CarrierAnalytics }) {
  const s = d.summary;
  const p = { date_from: d.date_from, date_to: d.date_to };
  const ex = (section: string) => ({ role: "carrier", section, ...p });
  const t = (extra: TripParams) => tripsHref({ role: "carrier", ...p, ...extra });
  const [metric, setMetric] = useState<CarrierMetric>("trips");
  const metrics: { key: CarrierMetric; label: string }[] = [
    { key: "trips", label: "Рейси" },
    { key: "tonnes", label: "Тонни" },
    ...(d.money ? [{ key: "freight" as const, label: "Дохід" }] : []),
  ];
  const fmt = metric === "trips" ? cnt : metric === "tonnes" ? fmtT : fmtUah;
  const tab = metric === "tonnes" ? "delivered" : "all";
  return (
    <div className="flex flex-col gap-3">
      <Tiles>
        <StatTile label="Рейсів за період" value={cnt(s.trips)} hint={`доставлено: ${s.delivered}`} href={t({ tab: "all" })} />
        <StatTile label="Перевезено" value={fmtT(s.tonnes)} href={t({ tab: "delivered" })} />
        {d.money && <StatTile label="Дохід (фрахт)" value={fmtUah(s.revenue)} href={t({ tab: "all" })} />}
        {d.money && <StatTile label="Середня ставка" value={s.rate_per_t == null ? "—" : `${fmtUah(s.rate_per_t)}/т`} hint="фрахт ÷ тонни" />}
        <StatTile label="Простої понад норму" value={hrs(s.idle_hours)} href={t({ tab: "all" })} />
        <StatTile label="Недостача" value={fmtT(s.shortage_t)} hint={`понад норму — у ${s.shortage_trips} рейс.`} href={t({ tab: "delivered" })} warn={s.shortage_trips > 0} />
      </Tiles>
      <Grid>
        <Card title="За днями" excel={ex("by_day")} wide>
          <div className="mb-2 flex gap-1" role="group" aria-label="Що показати">
            {metrics.map((m) => (
              <button key={m.key} aria-pressed={metric === m.key} onClick={() => setMetric(m.key)} className={metric === m.key ? "btn" : "btn-secondary"}>
                {m.label}
              </button>
            ))}
          </div>
          <Bars
            items={series(d.sections.by_day, d.date_from, d.date_to, (r) => (metric === "trips" ? r.trips : metric === "tonnes" ? r.tonnes : r.freight ?? 0), (b) =>
              t({ tab, date_from: b.from, date_to: b.to }),
            )}
            format={fmt}
            trend
          />
        </Card>
        <Card title="Завантаженість машин" hint="Дні в рейсі — від прибуття на завантаження до приймання; решта днів періоду — без рейсу." excel={ex("trucks")}>
          {d.sections.trucks.length ? (
            <div className="overflow-x-auto">
              <table className="list">
                <thead>
                  <tr><th>Тягач</th><th className="num">Рейсів</th><th className="num">У рейсі</th><th className="num">Без рейсу</th><th>Зайнятість</th></tr>
                </thead>
                <tbody>
                  {d.sections.trucks.map((r) => (
                    <tr key={r.tractor_id}>
                      <td><Link href={t({ q: r.plate, tab: "all" })}>{r.plate}</Link></td>
                      <td className="num">{r.trips}</td>
                      <td className="num">{r.busy_days} дн.</td>
                      <td className="num">{r.idle_days} дн.</td>
                      <td className="min-w-24"><ProgressBar percent={r.percent ?? 0} /><span className="text-[11px] text-quiet">{pct(r.percent)}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>Машин немає.</Empty>
          )}
        </Card>
        <Card title="Де чекаємо найдовше" hint="Середній час від прибуття до виїзду (завантаження) чи приймання (вивантаження)." excel={ex("points")}>
          <TopBars
            tone="plum"
            items={d.sections.points.map((r) => ({
              key: `${r.point}-${r.side}`,
              label: `${r.point} · ${r.side.toLowerCase()}`,
              value: r.avg_hours,
              text: hrs(r.avg_hours),
              sub: `${r.visits} заїзд. · найдовше ${hrs(r.max_hours)} · понад норму ${hrs(r.over_hours)}`,
            }))}
          />
        </Card>
        <Card title="Недостача по водіях" hint="Різниця ваги завантаження й вивантаження за талонами." excel={ex("drivers")}>
          {d.sections.drivers.length ? (
            <div className="overflow-x-auto">
              <table className="list">
                <thead>
                  <tr><th>Водій</th><th className="num">Зважено</th><th className="num">Недостача</th><th className="num">На рейс</th><th className="num">Понад норму</th></tr>
                </thead>
                <tbody>
                  {d.sections.drivers.map((r) => (
                    <tr key={r.driver_id}>
                      <td><Link href={t({ q: r.search, tab: "all" })}>{r.driver}</Link></td>
                      <td className="num">{r.weighed}</td>
                      <td className="num">{fmtT(r.shortage_t)}</td>
                      <td className="num">{fmtT(r.avg_t)}</td>
                      <td className="num">{r.over_trips ? <span className="font-semibold text-amber-800">{r.over_trips}</span> : 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>Зважених рейсів за період немає.</Empty>
          )}
        </Card>
        <Card title="Документи автопарку, що спливають" hint="Строк спливає за 30 днів або вже минув (незалежно від періоду)." excel={ex("docs")}>
          {d.sections.docs.length ? (
            <ul className="flex flex-col divide-y divide-line">
              {d.sections.docs.map((r, k) => (
                <li key={`${r.what}-${r.doc}-${k}`} className="flex flex-wrap gap-x-3 py-1">
                  <Link href="/cabinet/fleet" className="font-semibold">{r.what}</Link>
                  <span className="text-quiet">{r.doc}</span>
                  <span className="ml-auto"><Until date={r.date} /></span>
                </li>
              ))}
            </ul>
          ) : (
            <Empty>Усі документи чинні.</Empty>
          )}
        </Card>
      </Grid>
    </div>
  );
}

// --- Склад: відправник і одержувач ----------------------------------------------------------------

function SiteBoard({ d, company }: { d: SiteAnalytics; company: Company }) {
  const s = d.summary;
  const role = d.role;
  const p = { date_from: d.date_from, date_to: d.date_to };
  const ex = (section: string) => ({ role, section, ...p });
  // Відправник (не замовник) бачить машини, що вже виїхали, у вкладці «Відвантажено»
  const tab = role === "shipper" && !company.is_customer ? "shipped" : "all";
  const t = (extra: TripParams) => tripsHref({ role, tab, ...p, ...extra });
  const where = role === "shipper" ? "на завантаженні" : "на вивантаженні";
  return (
    <div className="flex flex-col gap-3">
      <Tiles>
        <StatTile label="Машин прибуло" value={cnt(s.cars)} href={t({})} />
        <StatTile label={role === "shipper" ? "Відвантажено" : "Прийнято"} value={fmtT(s.tonnes)} hint="за талонами зважування" href={t({})} />
        <StatTile label={`Середній час ${where}`} value={hrs(s.avg_stay_hours)} hint={role === "shipper" ? "від прибуття до виїзду" : "від прибуття до приймання"} />
        <StatTile
          label="Пропущено викликів черги"
          value={cnt(s.skipped + s.no_show)}
          hint={`викликано: ${s.called} · пропусків: ${s.skipped} · не з’явились: ${s.no_show}`}
          href="/cabinet/queue"
          warn={s.skipped + s.no_show > 0}
        />
        <StatTile label="Розбіжності ваги" value={`${s.discrepancies} з ${s.weighed}`} hint="рейсів, де вага завантаження й вивантаження різна" href={t({})} warn={s.discrepancies > 0} />
      </Tiles>
      <Grid>
        <Card title="Машини за днями" excel={ex("by_day")} wide>
          <Bars
            items={series(d.sections.by_day, d.date_from, d.date_to, (r) => r.cars, (b) => t({ date_from: b.from, date_to: b.to }))}
            format={cnt}
            trend
          />
        </Card>
        <Card title="Пікові години" hint="Коли машини прибувають: день тижня × година (київський час)." excel={ex("heatmap")} wide>
          <HeatTable cells={d.sections.heatmap} />
        </Card>
        <Card title="Розбіжності ваги з перевізниками" excel={ex("carriers")} wide>
          {d.sections.carriers.length ? (
            <div className="overflow-x-auto">
              <table className="list">
                <thead>
                  <tr><th>Перевізник</th><th className="num">Зважено</th><th className="num">З розбіжністю</th><th className="num">Різниця</th><th className="num">Частка</th></tr>
                </thead>
                <tbody>
                  {d.sections.carriers.map((r) => (
                    <tr key={r.carrier_id}>
                      <td><Link href={t({ q: r.carrier })}>{r.carrier}</Link></td>
                      <td className="num">{r.trips}</td>
                      <td className="num">{r.with_diff}</td>
                      <td className="num">{fmtT(r.diff_t)}</td>
                      <td className="num">{pct(r.percent)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>Зважених рейсів за період немає.</Empty>
          )}
        </Card>
      </Grid>
    </div>
  );
}

// --- Сторінка -------------------------------------------------------------------------------------

type AnyAnalytics = CustomerAnalytics | CarrierAnalytics | SiteAnalytics;

/** Аналітика за період: розділ для кожної ролі компанії; цифри ведуть до списку рейсів, таблиці — в Excel. */
export default function AnalyticsView() {
  const { company } = useSession();
  const roles = rolesOf(company);
  const [role, setRole] = useState<AnalyticsRole | undefined>(roles[0]);
  const [mode, setMode] = useState<Mode>("month");
  const [custom, setCustom] = useState(rangeOf("month"));
  const range = mode === "custom" ? custom : rangeOf(mode);
  const ready = !!role && !!range.from && !!range.to;
  const res = useApi<AnyAnalytics>(ready ? withParams(`analytics/${role}`, { date_from: range.from, date_to: range.to }) : null);
  const d = res.data && res.data.role === role ? res.data : null;

  return (
    <>
      <ControlPanel title="Аналітика">
        <div className="flex flex-wrap gap-1" role="group" aria-label="Період">
          {MODES.map((m) => (
            <button key={m.key} aria-pressed={mode === m.key} onClick={() => setMode(m.key)} className={mode === m.key ? "btn" : "btn-secondary"}>
              {m.label}
            </button>
          ))}
        </div>
        {mode === "custom" ? (
          <DateRange label="Дата рейсу" from={custom.from} to={custom.to} onChange={(from, to) => setCustom({ from, to })} />
        ) : (
          <span className="text-[12px] text-quiet">{fmtDate(range.from)} – {fmtDate(range.to)}</span>
        )}
      </ControlPanel>
      {roles.length > 1 && (
        <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="group" aria-label="Моя роль">
          {roles.map((r) => (
            <button
              key={r}
              aria-pressed={role === r}
              onClick={() => setRole(r)}
              className={`-mb-px shrink-0 border-b-2 px-3 py-1.5 text-[13px] whitespace-nowrap pointer-coarse:py-2.5 ${role === r ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
            >
              {ROLE_LABEL[r]}
            </button>
          ))}
        </div>
      )}
      <div className={`p-3 sm:p-4 ${res.loading && d ? "opacity-60" : ""}`}>
        {!role && <Empty>У компанії ще немає ролі на платформі.</Empty>}
        <Loading error={res.error} loading={res.loading && !d} />
        {d?.role === "customer" && <CustomerBoard d={d} />}
        {d?.role === "carrier" && <CarrierBoard d={d} />}
        {(d?.role === "shipper" || d?.role === "consignee") && <SiteBoard d={d} company={company} />}
        {d && <p className="mt-3 text-[11px] text-quiet">Період — за датою рейсу (як фільтр «Рейсів»). Скасовані рейси не враховуються.</p>}
      </div>
    </>
  );
}
