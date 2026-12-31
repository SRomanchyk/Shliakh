"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ControlPanel, Loading } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { CanDo, useSession } from "@/lib/session";
import type { CompanyBrief, OrderDetail, PointBrief } from "@/lib/types";

type Catalog = {
  cargo_types: { id: number; name: string; needs_temperature: boolean; default_body: string; vat_rate: string }[];
  bodies: { value: string; label: string }[];
  rate_units: { value: string; label: string }[];
  /** Ставки ПДВ вантажу (хвиля 5): 20 / 14 / 7 / 0 % / без ПДВ. */
  vat_rates: { value: string; label: string }[];
};

/** Відправники й одержувачі з точками — окремий довідник, лише для акредитованих компаній (403 — інакше). */
type Parties = {
  shippers: (CompanyBrief & { points: PointBrief[] })[];
  consignees: (CompanyBrief & { points: PointBrief[] })[];
  /** Увесь спільний довідник точок (Д-1): склад, з яким відправник ще не працював на платформі. */
  loading_points: PointBrief[];
  unloading_points: PointBrief[];
  /** До акредитації — пояснення: у списках лише власна компанія, публікація недоступна. */
  limited: string | null;
};

type Form = Record<string, string>;

const EMPTY: Form = {
  shipper: "", loading_point: "", consignee: "", unloading_point: "", cargo_type: "", cargo_name: "",
  cargo_price_per_t: "", packaging: "Навалом", accompanying_docs: "", total_t: "", trip_t: "25", body: "",
  temperature: "", date_from: "", date_to: "", rate_unit: "per_t", budget_rate: "", distance_km: "", notes: "",
  loading_point_note: "", unloading_point_note: "",
  loading_time_from: "", loading_time_to: "",  // години вікна завантаження (хвиля 4)
  loading_free_hours: "3", loading_idle_rate: "0", unloading_free_hours: "3", unloading_idle_rate: "0",
  idle_run_percent: "",
  // компенсації недовозу (задача 2.7): норма убутку, похибка ваг, вага для фрахту
  natural_loss_percent: "", scale_tolerance_percent: "0", freight_weight: "min",
  vat_rate: "",  // ставка ПДВ вантажу (хвиля 5): підставляється з довідника вантажів
};

const FREIGHT_WEIGHTS = [
  ["min", "за меншою з двох ваг"],
  ["unloaded", "за вагою на вивантаженні"],
  ["loaded", "за вагою на завантаженні"],
] as const;

/** Пункти для вибору: спершу точки компанії, далі — решта довідника (з позначкою «не перевірено»). */
function PointOptions({ own, all }: { own: PointBrief[]; all: PointBrief[] }) {
  const label = (p: PointBrief) => `${p.name} · ${p.address}${p.verified ? "" : " (не перевірено)"}`;
  const ownIds = new Set(own.map((p) => p.id));
  const rest = all.filter((p) => !ownIds.has(p.id));
  return (
    <>
      <option value="">— оберіть —</option>
      {own.length > 0 && (
        <optgroup label="Точки цієї компанії">
          {own.map((p) => <option key={p.id} value={p.id}>{label(p)}</option>)}
        </optgroup>
      )}
      {rest.length > 0 && (
        <optgroup label="Інші точки довідника">
          {rest.map((p) => <option key={p.id} value={p.id}>{label(p)}</option>)}
        </optgroup>
      )}
    </>
  );
}

function Row({ label, error, children, hint }: { label: string; error?: string; children: React.ReactNode; hint?: string }) {
  return (
    <label className="grid grid-cols-1 items-start gap-1 py-1 sm:grid-cols-[170px_minmax(0,1fr)] sm:gap-3">
      <span className="label sm:pt-1.5">{label}</span>
      <span className="flex min-w-0 flex-col gap-0.5">
        {children}
        {hint && !error && <span className="text-[11px] text-quiet">{hint}</span>}
        {error && <span className="text-[12px] text-red-700">{error}</span>}
      </span>
    </label>
  );
}

/** З-2. Нове замовлення: вантаж, обсяг, точки зі списку, період і ставка. */
export default function NewOrderView() {
  const router = useRouter();
  const { company } = useSession();
  const { data: cat, error } = useApi<Catalog>("catalog");
  const { data: parties, error: partiesError } = useApi<Parties>(company.is_customer ? "catalog/parties" : null);
  // До акредитації сервер дає лише власну компанію (чернетка можна, публікація — ні) і пояснення
  const partiesLocked = partiesError?.status === 403 ? partiesError.message : null;
  const partiesLimited = parties?.limited ?? null;
  const shippers = parties?.shippers ?? [];
  const consignees = parties?.consignees ?? [];
  const [f, setF] = useState<Form>(EMPTY);
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!company.is_customer) {
    return <p className="p-4 text-quiet">Замовлення створює лише компанія з роллю «замовник».</p>;
  }

  const set = (k: string, v: string) => setF((s) => ({ ...s, [k]: v }));
  const err = (k: string) => errors[k]?.[0];
  const shipper = shippers.find((c) => String(c.id) === f.shipper);
  const consignee = consignees.find((c) => String(c.id) === f.consignee);
  const cargo = cat?.cargo_types.find((c) => String(c.id) === f.cargo_type);
  const trips = Number(f.total_t) > 0 && Number(f.trip_t) > 0 ? Math.ceil(Number(f.total_t) / Number(f.trip_t)) : 0;

  async function submit(publish: boolean) {
    setBusy(true);
    setProblem(null);
    setErrors({});
    try {
      const order = await api<OrderDetail>("orders/new", { method: "POST", body: { ...f, customer: company.id, publish } });
      router.push(`/cabinet/orders/${order.id}`);
    } catch (e) {
      if (e instanceof ApiError) {
        const d = e.data as { errors?: Record<string, string[]> } | undefined;
        if (d?.errors) setErrors(d.errors);
        setProblem(e.message);
      } else setProblem("Немає зв’язку із сервером.");
      setBusy(false);
    }
  }

  return (
    <>
      <ControlPanel crumbs={[{ label: "Замовлення", href: "/cabinet/orders" }]} title="Нове">
        <CanDo action="orders">
          <button className="btn-secondary" disabled={busy || !cat || !!partiesLocked} onClick={() => submit(false)}>Зберегти чернетку</button>
          <CanDo trade>
            <button className="btn" disabled={busy || !cat || !!partiesLocked || !!partiesLimited} title={partiesLimited ?? undefined} onClick={() => submit(true)}>Опублікувати</button>
          </CanDo>
        </CanDo>
      </ControlPanel>
      <Loading error={error} loading={!cat && !error} />
      {cat && (
        <form className="grid gap-4 p-4 xl:grid-cols-2" onSubmit={(e) => e.preventDefault()}>
          {problem && <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-red-800 xl:col-span-2">{problem}</p>}
          {(partiesLocked || partiesLimited) && (
            <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-amber-900 xl:col-span-2">
              {partiesLocked ?? partiesLimited}
            </p>
          )}
          {partiesError && !partiesLocked && (
            <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-red-800 xl:col-span-2">
              Не вдалося завантажити відправників і одержувачів: {partiesError.message}
            </p>
          )}

          <section className="sheet">
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Вантаж і обсяг</h2>
            <Row label="Вид вантажу" error={err("cargo_type")}>
              <select className="field" value={f.cargo_type} onChange={(e) => {
                const c = cat.cargo_types.find((x) => String(x.id) === e.target.value);
                setF((s) => ({ ...s, cargo_type: e.target.value, cargo_name: s.cargo_name || c?.name || "", body: c?.default_body || s.body,
                  vat_rate: c?.vat_rate || s.vat_rate }));
              }}>
                <option value="">— оберіть —</option>
                {cat.cargo_types.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </Row>
            <Row label="Найменування для ТТН" error={err("cargo_name")} hint="Напр. «Кукурудза 3 клас, урожай 2026»">
              <input className="field" value={f.cargo_name} onChange={(e) => set("cargo_name", e.target.value)} />
            </Row>
            <Row label="Ціна вантажу, грн/т" error={err("cargo_price_per_t")} hint="Для ТТН, страхування й компенсації недостачі; для зерна й олійних — обов’язкова">
              <input className="field" inputMode="decimal" value={f.cargo_price_per_t} onChange={(e) => set("cargo_price_per_t", e.target.value)} />
            </Row>
            <Row label="Ставка ПДВ вантажу" error={err("vat_rate")}
              hint="Підставляється з довідника вантажів. Якщо відправник — не платник ПДВ, у ТТН буде «без ПДВ»">
              <select className="field" value={f.vat_rate} onChange={(e) => set("vat_rate", e.target.value)}>
                <option value="">— з довідника вантажів —</option>
                {cat.vat_rates.map((v) => <option key={v.value} value={v.value}>{v.label}</option>)}
              </select>
            </Row>
            <Row label="Пакування" error={err("packaging")}>
              <input className="field" value={f.packaging} onChange={(e) => set("packaging", e.target.value)} />
            </Row>
            <Row label="Супровідні документи" error={err("accompanying_docs")}>
              <input className="field" value={f.accompanying_docs} onChange={(e) => set("accompanying_docs", e.target.value)} />
            </Row>
            <Row label="Обсяг, т" error={err("total_t")}>
              <input className="field" inputMode="decimal" value={f.total_t} onChange={(e) => set("total_t", e.target.value)} />
            </Row>
            <Row label="Обсяг рейсу, т" error={err("trip_t")} hint={trips ? `Вийде ${trips} рейсів` : undefined}>
              <input className="field" inputMode="decimal" value={f.trip_t} onChange={(e) => set("trip_t", e.target.value)} />
            </Row>
            <Row label="Тип кузова" error={err("body")}>
              <select className="field" value={f.body} onChange={(e) => set("body", e.target.value)}>
                <option value="">— оберіть —</option>
                {cat.bodies.map((b) => <option key={b.value} value={b.value}>{b.label}</option>)}
              </select>
            </Row>
            {/* Компенсації недовозу (задача 2.7): недостача понад норму убутку й похибку ваг — за ціною вантажу */}
            <Row
              label="Норма убутку"
              error={err("natural_loss_percent") || err("scale_tolerance_percent")}
              hint="Недостача в межах норми природного убутку й похибки ваг не компенсується. Порожня норма — з довідника вантажів (0,5 %)"
            >
              <span className="flex flex-wrap items-center gap-2 text-[13px]">
                <input className="field w-20 text-right" inputMode="decimal" placeholder="0,5" aria-label="Норма природного убутку, %"
                  value={f.natural_loss_percent} onChange={(e) => set("natural_loss_percent", e.target.value)} />
                <span>% і похибка ваг</span>
                <input className="field w-20 text-right" inputMode="decimal" aria-label="Допустима похибка ваг, %"
                  value={f.scale_tolerance_percent} onChange={(e) => set("scale_tolerance_percent", e.target.value)} />
                <span>%</span>
              </span>
            </Row>
            {f.rate_unit === "per_t" && (
              <Row label="Фрахт за тонну" error={err("freight_weight")} hint="За якою вагою рахувати фрахт після приймання">
                <select className="field" value={f.freight_weight} onChange={(e) => set("freight_weight", e.target.value)}>
                  {FREIGHT_WEIGHTS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                </select>
              </Row>
            )}
            {(f.body === "reefer" || cargo?.needs_temperature) && (
              <Row label="Температурний режим" error={err("temperature")}>
                <input className="field" placeholder="+2…+6 °C" value={f.temperature} onChange={(e) => set("temperature", e.target.value)} />
              </Row>
            )}
          </section>

          <section className="sheet">
            <h2 className="mb-2 text-[13px] font-semibold text-plum">Маршрут, період і ставка</h2>
            <Row label="Вантажовідправник" error={err("shipper")} hint="Точку можна вибрати з усього довідника — навіть склад, з яким відправник ще не працював">
              <select className="field" value={f.shipper} onChange={(e) => {
                const c = shippers.find((x) => String(x.id) === e.target.value);
                setF((s) => ({ ...s, shipper: e.target.value, loading_point: c?.points.length === 1 ? String(c.points[0].id) : "" }));
              }}>
                <option value="">— оберіть —</option>
                {shippers.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
              </select>
            </Row>
            <Row label="Пункт навантаження" error={err("loading_point")}>
              <select className="field" value={f.loading_point} disabled={!shipper} onChange={(e) => set("loading_point", e.target.value)}>
                <PointOptions own={shipper?.points ?? []} all={parties?.loading_points ?? []} />
              </select>
            </Row>
            <Row label="Примітка до точки" error={err("loading_point_note")} hint="Саме для цього замовлення: ворота, контакт, де чекати">
              <input className="field" maxLength={500} value={f.loading_point_note} onChange={(e) => set("loading_point_note", e.target.value)} />
            </Row>
            <Row label="Вантажоодержувач" error={err("consignee")}>
              <select className="field" value={f.consignee} onChange={(e) => {
                const c = consignees.find((x) => String(x.id) === e.target.value);
                setF((s) => ({ ...s, consignee: e.target.value, unloading_point: c?.points.length === 1 ? String(c.points[0].id) : "" }));
              }}>
                <option value="">— оберіть —</option>
                {consignees.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
              </select>
            </Row>
            <Row label="Пункт розвантаження" error={err("unloading_point")}>
              <select className="field" value={f.unloading_point} disabled={!consignee} onChange={(e) => set("unloading_point", e.target.value)}>
                <PointOptions own={consignee?.points ?? []} all={parties?.unloading_points ?? []} />
              </select>
            </Row>
            <Row label="Примітка до точки" error={err("unloading_point_note")} hint="Саме для цього замовлення: ворота, контакт, де чекати">
              <input className="field" maxLength={500} value={f.unloading_point_note} onChange={(e) => set("unloading_point_note", e.target.value)} />
            </Row>
            <Row label="Відстань, км" error={err("distance_km")}>
              <input className="field" inputMode="numeric" value={f.distance_km} onChange={(e) => set("distance_km", e.target.value)} />
            </Row>
            <Row label="Завантаження з" error={err("date_from")}>
              <input className="field" type="date" value={f.date_from} onChange={(e) => set("date_from", e.target.value)} />
            </Row>
            <Row label="Завантаження по" error={err("date_to")}>
              <input className="field" type="date" value={f.date_to} onChange={(e) => set("date_to", e.target.value)} />
            </Row>
            <Row label="Години завантаження" error={err("loading_time_from") || err("loading_time_to")} hint="Щодня в межах періоду, напр. з 08:00 до 14:00. Порожньо — у години роботи точки">
              <span className="flex items-center gap-2">
                з <input className="field w-28" type="time" aria-label="Завантаження з (година)" value={f.loading_time_from} onChange={(e) => set("loading_time_from", e.target.value)} />
                до <input className="field w-28" type="time" aria-label="Завантаження до (година)" value={f.loading_time_to} onChange={(e) => set("loading_time_to", e.target.value)} />
              </span>
            </Row>
            <Row label="Ставка" error={err("rate_unit")}>
              <span className="flex gap-4 pt-1">
                {cat.rate_units.map((r) => (
                  <label key={r.value} className="flex items-center gap-1.5">
                    <input type="radio" name="rate_unit" checked={f.rate_unit === r.value} onChange={() => set("rate_unit", r.value)} />
                    {r.label}
                  </label>
                ))}
              </span>
            </Row>
            <Row label={`Бюджет, ${f.rate_unit === "per_t" ? "грн/т" : "грн/рейс"}`} error={err("budget_rate")} hint="Порожньо — перевізники самі запропонують ціну">
              <input className="field" inputMode="decimal" value={f.budget_rate} onChange={(e) => set("budget_rate", e.target.value)} />
            </Row>
            {([["loading", "Простій на завантаженні"], ["unloading", "Простій на вивантаженні"]] as const).map(([point, label]) => {
              const free = `${point}_free_hours`;
              const rate = `${point}_idle_rate`;
              return (
                <Row
                  key={point}
                  label={label}
                  error={err(free) || err(rate)}
                  hint={Number(f[rate]) > 0
                    ? "За кожну годину понад безкоштовний час; окремим рядком у рахунку на фрахт, без плати платформи"
                    : `Ставка 0 — простій фіксується в ТТН, але не оплачується.${point === "unloading" ? " На вивантаженні час рахується до приймання." : ""} Умову бачать перевізники до пропозиції`}
                >
                  <span className="flex flex-wrap items-center gap-2 text-[13px]">
                    <input className="field w-20 text-right" inputMode="decimal" aria-label={`${label}: безкоштовний час, год`}
                      value={f[free]} onChange={(e) => set(free, e.target.value)} />
                    <span>год безкоштовно, понад норму</span>
                    <input className="field w-24 text-right" inputMode="decimal" aria-label={`${label}: ставка, грн/год`}
                      value={f[rate]} onChange={(e) => set(rate, e.target.value)} />
                    <span>грн/год</span>
                  </span>
                </Row>
              );
            })}
            <Row
              label="Компенсація холостої подачі"
              error={err("idle_run_percent")}
              hint="Якщо ви скасуєте рейс менш ніж за 12 год до початку завантаження, перевізник отримає цей відсоток фрахту рейсу. Порожньо — без компенсації. Умову бачать перевізники до пропозиції"
            >
              <span className="flex flex-wrap items-center gap-2 text-[13px]">
                <input className="field w-20 text-right" inputMode="decimal" aria-label="Компенсація холостої подачі, %"
                  value={f.idle_run_percent} onChange={(e) => set("idle_run_percent", e.target.value)} />
                <span>% фрахту</span>
              </span>
            </Row>
            <Row label="Примітки" error={err("notes")} hint="Бачить лише ваша компанія">
              <textarea className="field h-16 py-1" value={f.notes} onChange={(e) => set("notes", e.target.value)} />
            </Row>
          </section>
        </form>
      )}
    </>
  );
}
