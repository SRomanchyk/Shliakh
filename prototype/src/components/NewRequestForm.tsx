"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  bodyTypes,
  cargoTypes,
  cities,
  demoOffers,
  formatDate,
  formatUah,
  loadingWindows,
  roadDistanceKm,
  temperatureModes,
  type Offer,
  type Trip,
} from "@/data/demo";
import { addTrip, nextTripId } from "@/lib/demoStore";

type Form = {
  from: string;
  to: string;
  date: string;
  window: string;
  cargo: string;
  weight: string;
  body: (typeof bodyTypes)[number];
  temp: string;
  budget: string;
};

const initial: Form = {
  from: "Полтава",
  to: "Чорноморськ",
  date: "2026-12-22",
  window: "07:00–10:00",
  cargo: "Пшениця, 3 клас",
  weight: "22",
  body: "Зерновоз",
  temp: temperatureModes[0],
  budget: "48400",
};

const fieldCls =
  "h-12 w-full rounded-lg border border-neutral-300 bg-white px-3 text-[15px] text-neutral-900 focus:border-teal-600 focus:outline-none focus:ring-3 focus:ring-teal-200 disabled:bg-neutral-100 disabled:text-neutral-500";
const labelCls = "flex flex-col gap-1.5 text-sm font-semibold text-neutral-700";

function validate(f: Form): string[] {
  const errors: string[] = [];
  if (f.from === f.to) errors.push("Пункти завантаження й вивантаження мають відрізнятися.");
  if (!f.date) errors.push("Вкажіть дату завантаження.");
  const w = Number(f.weight.replace(",", "."));
  if (!(w >= 1 && w <= 40)) errors.push("Вкажіть вагу від 1 до 40 т.");
  if (!(Number(f.budget) >= 1000)) errors.push("Вкажіть бюджет від 1 000 грн.");
  return errors;
}

/** Плановий час прибуття: початок вікна + 1 год на завантаження + дорога зі швидкістю 60 км/год */
function plannedArrival(f: Form, km: number): string {
  const start = new Date(`${f.date}T${f.window.slice(0, 5)}:00`);
  const arrive = new Date(start.getTime() + (1 + Math.ceil(km / 60)) * 3600_000);
  const dd = String(arrive.getDate()).padStart(2, "0");
  const mm = String(arrive.getMonth() + 1).padStart(2, "0");
  const h = arrive.getHours();
  const hh = (n: number) => String(n % 24).padStart(2, "0");
  return `${dd}.${mm}, ${hh(h)}:00–${hh(h + 3)}:00`;
}

export default function NewRequestForm() {
  const router = useRouter();
  const [f, setF] = useState<Form>(initial);
  const [errors, setErrors] = useState<string[]>([]);
  const [phase, setPhase] = useState<"form" | "loading" | "offers">("form");
  const [offers, setOffers] = useState<Offer[]>([]);

  const km = roadDistanceKm(f.from, f.to);
  const weight = Number(f.weight.replace(",", ".")) || 0;
  const budget = Number(f.budget) || 0;

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setF((prev) => ({ ...prev, [key]: value }));

  useEffect(() => {
    if (phase !== "loading") return;
    const timer = setTimeout(() => setPhase("offers"), 1400);
    return () => clearTimeout(timer);
  }, [phase]);

  function publish(e: React.FormEvent) {
    e.preventDefault();
    const errs = validate(f);
    setErrors(errs);
    if (errs.length) return;
    setOffers(demoOffers(f.body, budget, f.date, f.window));
    setPhase("loading");
  }

  function choose(offer: Offer) {
    const trip: Trip = {
      id: nextTripId(),
      from: f.from,
      to: f.to,
      distanceKm: km,
      cargo: f.cargo,
      weightT: weight,
      body: f.body,
      carrier: offer.carrier.name,
      status: "Підпис договору",
      arrival: plannedArrival(f, km),
      arrivalNote: "план",
      freightUah: offer.priceUah,
    };
    addTrip(trip);
    router.push("/customer");
  }

  if (phase !== "form") {
    return (
      <div className="mt-6 flex flex-col gap-6">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-2xl border border-neutral-200 bg-white px-5 py-4 text-sm">
          <span className="font-bold text-neutral-900">{f.from} → {f.to} · {km} км</span>
          <span>{f.cargo}, {f.weight} т</span>
          <span>{f.body}{f.body === "Рефрижератор" ? `, ${f.temp}` : ""}</span>
          <span>Завантаження {formatDate(f.date)}, {f.window}</span>
          <span>Бюджет {formatUah(budget)}</span>
          <button
            type="button"
            onClick={() => setPhase("form")}
            className="ml-auto min-h-10 rounded-full border border-neutral-300 px-4 font-semibold hover:border-neutral-900"
          >
            Змінити заявку
          </button>
        </div>

        {phase === "loading" ? (
          <div role="status" className="flex items-center gap-4 rounded-2xl border border-neutral-200 bg-white px-6 py-10">
            <span className="size-8 animate-spin rounded-full border-4 border-teal-200 border-t-teal-600 motion-reduce:animate-none" aria-hidden="true" />
            <div>
              <div className="font-bold">Збираємо пропозиції…</div>
              <div className="text-sm text-neutral-600">Заявку бачать лише акредитовані перевізники з кузовом «{f.body}».</div>
            </div>
          </div>
        ) : (
          <section aria-labelledby="offers-title">
            <h2 id="offers-title" className="text-2xl font-bold tracking-tight">Пропозиції перевізників</h2>
            <p className="mt-1 text-sm text-neutral-600">
              Отримано {offers.length} пропозиції. Оберіть одну: платформа згенерує договір-заявку для підпису обома сторонами.
            </p>
            <ul className="mt-4 flex flex-col gap-4">
              {offers.map((o) => (
                <li key={o.carrier.name} className="flex flex-wrap items-center gap-6 rounded-2xl border border-neutral-200 bg-white px-6 py-5">
                  <div className="min-w-60 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-lg font-bold">{o.carrier.name}</h3>
                      <span
                        className={`rounded-full px-3 py-1 text-xs font-semibold ${
                          o.carrier.level === 3 ? "bg-neutral-900 text-teal-300" : "bg-teal-100 text-teal-900"
                        }`}
                      >
                        Рівень {o.carrier.level} · {o.carrier.levelLabel}
                      </span>
                    </div>
                    <div className="mt-1 text-sm text-neutral-600">
                      {o.carrier.truck} · подача {o.pickup} ·{" "}
                      <a
                        href={`/carriers/${o.carrier.slug}`}
                        target="_blank"
                        rel="noopener"
                        className="font-semibold text-teal-800 underline underline-offset-2"
                      >
                        профіль перевізника ↗
                      </a>
                    </div>
                  </div>
                  <dl className="flex flex-wrap gap-6 text-sm">
                    <div>
                      <dt className="text-neutral-500">Рейтинг</dt>
                      <dd className="flex items-center gap-1 text-base font-bold">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="#f59e0b" aria-hidden="true">
                          <path d="m12 2 3 6.5 7 .8-5.2 4.8 1.4 7L12 17.6 5.8 21l1.4-7L2 9.3l7-.8z" />
                        </svg>
                        {o.carrier.rating.toLocaleString("uk-UA")}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-neutral-500">Рейсів</dt>
                      <dd className="text-base font-bold">{o.carrier.tripsDone}</dd>
                    </div>
                    <div>
                      <dt className="text-neutral-500">Вчасно</dt>
                      <dd className="text-base font-bold">{o.carrier.onTimePct}%</dd>
                    </div>
                  </dl>
                  <div className="min-w-36 text-right">
                    <div className="text-2xl font-bold tracking-tight">{formatUah(o.priceUah)}</div>
                    <div className="text-xs text-neutral-500">
                      {weight > 0 ? `${Math.round(o.priceUah / weight).toLocaleString("uk-UA")} грн/т · ` : ""}комісія 4%: {formatUah(Math.round(o.priceUah * 0.04))}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => choose(o)}
                    className="min-h-11 rounded-full bg-teal-400 px-6 font-semibold text-neutral-900 hover:bg-teal-300"
                  >
                    Обрати
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    );
  }

  return (
    <form onSubmit={publish} noValidate className="mt-6 flex flex-wrap items-start gap-6">
      <div className="grid min-w-0 flex-[999_1_480px] grid-cols-1 gap-5 rounded-2xl border border-neutral-200 bg-white p-6 sm:grid-cols-2">
        <label className={labelCls}>
          Звідки
          <select className={fieldCls} value={f.from} onChange={(e) => set("from", e.target.value)}>
            {cities.map((c) => <option key={c.name}>{c.name}</option>)}
          </select>
        </label>
        <label className={labelCls}>
          Куди
          <select className={fieldCls} value={f.to} onChange={(e) => set("to", e.target.value)}>
            {cities.map((c) => <option key={c.name}>{c.name}</option>)}
          </select>
        </label>
        <label className={labelCls}>
          Дата завантаження
          <input type="date" className={fieldCls} value={f.date} onChange={(e) => set("date", e.target.value)} />
        </label>
        <label className={labelCls}>
          Вікно завантаження
          <select className={fieldCls} value={f.window} onChange={(e) => set("window", e.target.value)}>
            {loadingWindows.map((w) => <option key={w}>{w}</option>)}
          </select>
        </label>
        <label className={labelCls}>
          Вантаж
          <select
            className={fieldCls}
            value={f.cargo}
            onChange={(e) => {
              const cargo = e.target.value;
              setF((prev) => ({ ...prev, cargo, body: cargo === "Молочна продукція" ? "Рефрижератор" : prev.body }));
            }}
          >
            {cargoTypes.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label className={labelCls}>
          Вага, т
          <input inputMode="decimal" className={fieldCls} value={f.weight} onChange={(e) => set("weight", e.target.value)} />
        </label>

        <fieldset className="sm:col-span-2">
          <legend className="text-sm font-semibold text-neutral-700">Тип кузова</legend>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {bodyTypes.map((b) => (
              <label
                key={b}
                className={`flex min-h-11 cursor-pointer items-center gap-2 rounded-full border px-4 text-[15px] font-semibold has-focus-visible:ring-3 has-focus-visible:ring-teal-200 ${
                  f.body === b ? "border-neutral-900 bg-neutral-900 text-white" : "border-neutral-300 bg-white text-neutral-800 hover:border-neutral-900"
                }`}
              >
                <input type="radio" name="body" value={b} checked={f.body === b} onChange={() => set("body", b)} className="sr-only" />
                {b}
              </label>
            ))}
          </div>
          {f.cargo === "Молочна продукція" && f.body !== "Рефрижератор" && (
            <p className="mt-2 text-sm text-amber-800">Молочну продукцію возять лише рефрижератором.</p>
          )}
        </fieldset>

        <label className={labelCls}>
          Температурний режим
          <select
            className={fieldCls}
            value={f.body === "Рефрижератор" ? f.temp : ""}
            disabled={f.body !== "Рефрижератор"}
            onChange={(e) => set("temp", e.target.value)}
          >
            {f.body === "Рефрижератор" ? (
              temperatureModes.map((t) => <option key={t}>{t}</option>)
            ) : (
              <option value="">Не потрібен для кузова «{f.body}»</option>
            )}
          </select>
        </label>
        <label className={labelCls}>
          Бюджет на рейс, грн
          <input inputMode="numeric" className={fieldCls} value={f.budget} onChange={(e) => set("budget", e.target.value.replace(/\D/g, ""))} />
        </label>
      </div>

      <aside className="flex flex-[1_1_300px] flex-col gap-4 rounded-2xl border border-neutral-200 bg-white p-6">
        <h2 className="text-xl font-bold tracking-tight">Підсумок</h2>
        <dl className="flex flex-col gap-2 text-[15px]">
          <div className="flex justify-between gap-4"><dt>Маршрут</dt><dd className="text-right font-semibold">{f.from} → {f.to}</dd></div>
          <div className="flex justify-between gap-4"><dt>Відстань, орієнтовно</dt><dd className="font-semibold">{km} км</dd></div>
          <div className="flex justify-between gap-4"><dt>Бюджет</dt><dd className="font-semibold">{formatUah(budget)}</dd></div>
          <div className="flex justify-between gap-4"><dt>За тонну</dt><dd className="font-semibold">{weight > 0 ? formatUah(Math.round(budget / weight)) : "—"}</dd></div>
          <div className="flex justify-between gap-4"><dt>За кілометр</dt><dd className="font-semibold">{km > 0 ? formatUah(Math.round(budget / km)) : "—"}</dd></div>
        </dl>
        <p className="border-t border-neutral-200 pt-3 text-sm leading-relaxed text-neutral-600">
          Заявку побачать лише акредитовані перевізники з потрібним кузовом. Оплата резервується і йде перевізнику тільки після підтвердженого вивантаження. Вантаж страхується автоматично.
        </p>
        {errors.length > 0 && (
          <ul role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-800">
            {errors.map((er) => <li key={er}>{er}</li>)}
          </ul>
        )}
        <button type="submit" className="min-h-12 rounded-full bg-teal-400 px-6 font-semibold text-neutral-900 hover:bg-teal-300">
          Опублікувати заявку
        </button>
      </aside>
    </form>
  );
}
