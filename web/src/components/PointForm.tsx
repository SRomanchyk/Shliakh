"use client";

import { useState } from "react";
import { Dialog, Problem, Row, ScanInput, useForm, type FormValues } from "@/components/FormKit";
import MapPicker from "@/components/MapPicker";
import { MapsLink, VerifiedBadge } from "@/components/PointBits";
import TerritoryPicker from "@/components/TerritoryPicker";
import { api, ApiError, withParams } from "@/lib/api";
import { POINT_KIND, POINT_USE, QUEUE_MODE, TITLE_DOC } from "@/lib/choices";
import type { Point, PointDuplicate, Schedule } from "@/lib/types";

const str = (v: string | number | null | undefined) => (v == null ? "" : String(v));
const num = (v: unknown) => (v === "" || v == null ? null : Number(String(v).replace(",", ".")));

const DAYS = [
  ["mon", "Пн"], ["tue", "Вт"], ["wed", "Ср"], ["thu", "Чт"], ["fri", "Пт"], ["sat", "Сб"], ["sun", "Нд"],
] as const;
type Day = (typeof DAYS)[number][0];
/** Рядок графіка у формі: працює чи ні, з — по (одна зміна на день; перерви — у примітках). */
type DayRow = { on: boolean; from: string; to: string };

function scheduleRows(s: Schedule | undefined): Record<Day, DayRow> {
  const empty = !s || Object.keys(s).length === 0;
  return Object.fromEntries(
    DAYS.map(([d], i) => {
      const spans = s?.[d] ?? [];
      if (empty) return [d, { on: i < 5, from: "08:00", to: "20:00" }];
      return [d, spans.length ? { on: true, from: spans[0][0], to: spans[spans.length - 1][1] } : { on: false, from: "08:00", to: "20:00" }];
    }),
  ) as Record<Day, DayRow>;
}

function scheduleJson(rows: Record<Day, DayRow>): string {
  return JSON.stringify(Object.fromEntries(DAYS.map(([d]) => [d, rows[d].on ? [[rows[d].from, rows[d].to]] : []])));
}

/** В-1 / О-1 (Д-1). Точка спільного довідника: офіційна адреса за КАТОТТГ, мітка на карті,
 *  примітки для водіїв, графік і пропускна здатність. Перед збереженням нової — перевірка дублікатів. */
export default function PointForm({
  item,
  canOwn,
  onClose,
  onSaved,
  onUseExisting,
}: {
  item?: Point;
  /** Компанія може заявити «це мій склад» (відправник чи одержувач). */
  canOwn: boolean;
  onClose: () => void;
  onSaved: () => void;
  /** Користувач вибрав наявну точку замість нової: додати її до своїх. */
  onUseExisting: (id: number) => void;
}) {
  const f = useForm<FormValues>({
    name: str(item?.name), kind: str(item?.kind), use: item?.use ?? "loading",
    settlement: item?.settlement ?? null, street: str(item?.street), building: str(item?.building),
    lat: str(item?.lat), lng: str(item?.lng), entrance_note: str(item?.entrance_note),
    throughput_per_hour: str(item?.throughput_per_hour), queue_mode: item?.queue_mode ?? "none",
    ramps: str(item?.ramps ?? 1), has_scales: item?.has_scales ?? true, scales_max_t: str(item?.scales_max_t),
    contact_name: str(item?.contact_name), contact_phone: str(item?.contact_phone),
    queue_required: item?.queue_required ?? false, i_own: false, title_doc_kind: str(item?.title_doc_kind),
  });
  const [days, setDays] = useState(() => scheduleRows(item?.schedule));
  const [dups, setDups] = useState<{ list: PointDuplicate[]; canConfirm: boolean } | null>(null);
  const v = f.values;
  const text = (name: string, extra: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <input className="field" value={str(v[name] as string)} onChange={(e) => f.set(name, e.target.value)} {...extra} />
  );
  const setDay = (d: Day, patch: Partial<DayRow>) => setDays((s) => ({ ...s, [d]: { ...s[d], ...patch } }));

  async function save(confirmNew = false) {
    const body: FormValues = { ...v, schedule: scheduleJson(days) };
    if (!item && !confirmNew) {
      // Одна точка — один склад: спершу дивимось, чи немає вже цієї адреси чи складу поруч
      try {
        const r = await api<{ duplicates: PointDuplicate[] }>(withParams("points/duplicates", {
          settlement: str(v.settlement as number), street: str(v.street as string), building: str(v.building as string),
          lat: str(v.lat as string), lng: str(v.lng as string),
        }));
        if (r.duplicates.length) {
          setDups({ list: r.duplicates, canConfirm: !r.duplicates.some((d) => d.reason === "address") });
          return;
        }
      } catch (e) {
        if (!(e instanceof ApiError)) return;
      }
    }
    if (confirmNew) body.confirm_new = true;
    if (await f.submit(item ? `points/${item.id}/edit` : "points/new", body, true)) onSaved();
  }

  async function toggleActive() {
    if (!item) return;
    const q = item.is_active
      ? `Позначити «${item.name}» як таку, що не працює? У нових замовленнях її не можна буде вибрати.`
      : `Знову відкрити «${item.name}»?`;
    if (window.confirm(q) && (await f.submit(`points/${item.id}/edit`, { is_active: !item.is_active }))) onSaved();
  }

  if (dups) {
    return (
      <Dialog title="Схоже, ця точка вже є" onClose={() => setDups(null)}
        footer={
          <>
            {dups.canConfirm && (
              <button className="btn" disabled={f.busy} onClick={() => { setDups(null); save(true); }}>Ні, це інший склад — зберегти</button>
            )}
            <button className="btn-secondary" onClick={() => setDups(null)}>Повернутися до форми</button>
          </>
        }>
        <Problem text={f.problem} />
        <p className="mb-2">
          {dups.canConfirm
            ? "Поруч уже є точки. Якщо це той самий склад — оберіть його: одна точка на склад, спільна для всіх."
            : "Точка з такою адресою вже є в довіднику. Оберіть її — вона з’явиться у ваших точках."}
        </p>
        <ul className="flex flex-col gap-2">
          {dups.list.map((d) => (
            <li key={d.id} className="flex flex-wrap items-start gap-2 rounded border border-line p-2">
              <div className="min-w-0 flex-1">
                <span className="font-semibold">{d.name}</span> <VerifiedBadge verified={d.verified} />
                <div className="text-[12px] text-quiet">{d.address} · {d.reason_display}{d.owner_name && ` · власник: ${d.owner_name}`}</div>
                <MapsLink lat={d.lat} lng={d.lng} />
              </div>
              <button className="btn-secondary shrink-0" onClick={() => onUseExisting(d.id)}>Це вона — додати до моїх</button>
            </li>
          ))}
        </ul>
      </Dialog>
    );
  }

  return (
    <Dialog wide title={item ? item.name : "Нова точка"} onClose={onClose}
      footer={
        <>
          <button className="btn" disabled={f.busy} onClick={() => save()}>{f.busy ? "Зберігаю…" : "Зберегти"}</button>
          <button className="btn-secondary" disabled={f.busy} onClick={onClose}>Скасувати</button>
          {item && (
            <button className="btn-secondary ml-auto" disabled={f.busy} onClick={toggleActive}>
              {item.is_active ? "Точка не працює" : "Точка знову працює"}
            </button>
          )}
        </>
      }>
      <Problem text={f.problem} />
      {item?.verified && (
        <p className="mb-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] text-amber-900">
          Точку перевірено оператором. Якщо змінити населений пункт, вулицю, номер чи мітку на карті, позначку «перевірено» буде знято до нової перевірки.
        </p>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <div>
          <Row label="Назва" error={f.err("name")} hint="Як її знають водії, напр. «Тік №2, с. Мачухи»">{text("name", { maxLength: 200 })}</Row>
          <Row label="Тип" error={f.err("kind")}>
            <select className="field" value={str(v.kind as string)} onChange={(e) => f.set("kind", e.target.value)}>
              <option value="">— оберіть —</option>
              {POINT_KIND.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Row>
          <Row label="Призначення" error={f.err("use")}>
            <select className="field" value={str(v.use as string)} onChange={(e) => f.set("use", e.target.value)}>
              {POINT_USE.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Row>
          <div className="grid grid-cols-1 items-start gap-1 py-1 sm:grid-cols-[170px_minmax(0,1fr)] sm:gap-3">
            <span className="label sm:pt-1.5">Населений пункт</span>
            <TerritoryPicker value={(v.settlement as number) ?? null} label={item?.settlement_label}
              error={f.err("settlement")} onChange={(t) => f.set("settlement", t?.id ?? null)} />
          </div>
          <Row label="Вулиця" error={f.err("street")} hint="Офіційна адреса об’єкта — з документа на право власності чи оренди">{text("street", { maxLength: 200, placeholder: "вул. Заводська" })}</Row>
          <Row label="Номер" error={f.err("building")}>{text("building", { maxLength: 30, placeholder: "12" })}</Row>
          <Row label="Примітки для водіїв" error={f.err("entrance_note")} hint="Ворота, рампа, ваги, «в’їзд з боку траси», де чекати черги">
            <textarea className="field min-h-16" maxLength={1000} value={str(v.entrance_note as string)} onChange={(e) => f.set("entrance_note", e.target.value)} />
          </Row>
          <Row label="Контактна особа" error={f.err("contact_name")}>{text("contact_name", { maxLength: 150 })}</Row>
          <Row label="Телефон" error={f.err("contact_phone")}>{text("contact_phone", { type: "tel", maxLength: 20, placeholder: "+380…" })}</Row>
          {!item && canOwn && (
            <Row label="Це наш склад">
              <label className="flex items-center gap-1.5 pt-1">
                <input type="checkbox" checked={!!v.i_own} onChange={(e) => f.set("i_own", e.target.checked)} /> ми власник або орендар
              </label>
            </Row>
          )}
          {(item?.is_owner || (!item && v.i_own)) && (
            <>
              <Row label="Документ на об’єкт" error={f.err("title_doc_kind")} hint="За ним оператор перевіряє адресу">
                <select className="field" value={str(v.title_doc_kind as string)} onChange={(e) => f.set("title_doc_kind", e.target.value)}>
                  <option value="">— оберіть —</option>
                  {TITLE_DOC.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              </Row>
              <Row label="Скан документа" error={f.err("title_doc_scan")}>
                <ScanInput has={!!item?.has_title_doc_scan} href={item ? `/api/points/${item.id}/title-doc` : undefined}
                  onChange={(file) => f.setFile("title_doc_scan", file)} />
              </Row>
            </>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <span className="label">Мітка на карті</span>
          <MapPicker lat={num(v.lat)} lng={num(v.lng)} onPick={(lat, lng) => { f.set("lat", String(lat)); f.set("lng", String(lng)); }} />
          <span className="text-[11px] text-quiet">Клацніть на карті, щоб поставити мітку на в’їзді; мітку можна перетягнути. Коліщатко миші — масштаб.</span>
          <div className="grid grid-cols-2 gap-2">
            <label className="flex flex-col gap-0.5">
              <span className="label">Широта</span>
              {text("lat", { inputMode: "decimal" })}
              {f.err("lat") && <span className="text-[12px] text-red-700">{f.err("lat")}</span>}
            </label>
            <label className="flex flex-col gap-0.5">
              <span className="label">Довгота</span>
              {text("lng", { inputMode: "decimal" })}
              {f.err("lng") && <span className="text-[12px] text-red-700">{f.err("lng")}</span>}
            </label>
          </div>
          {num(v.lat) && num(v.lng) ? <MapsLink lat={str(v.lat as string)} lng={str(v.lng as string)} /> : null}

          <span className="label mt-2">Графік роботи</span>
          <div className="flex flex-col gap-1">
            {DAYS.map(([d, label]) => (
              <div key={d} className="flex items-center gap-2 text-[13px]">
                <label className="flex w-14 items-center gap-1.5">
                  <input type="checkbox" checked={days[d].on} onChange={(e) => setDay(d, { on: e.target.checked })} /> {label}
                </label>
                {days[d].on ? (
                  <>
                    <input className="field w-24" type="time" value={days[d].from} aria-label={`${label}: з`} onChange={(e) => setDay(d, { from: e.target.value })} />
                    —
                    <input className="field w-24" type="time" value={days[d].to === "24:00" ? "23:59" : days[d].to} aria-label={`${label}: по`}
                      onChange={(e) => setDay(d, { to: e.target.value === "23:59" ? "24:00" : e.target.value })} />
                  </>
                ) : (
                  <span className="text-quiet">вихідний</span>
                )}
              </div>
            ))}
            <span className="text-[11px] text-quiet">Цілодобово — з 00:00 по 23:59. Перерви й сезонний режим поки пишіть у примітках.</span>
            {(f.err("schedule") || f.err("hours")) && <span className="text-[12px] text-red-700">{f.err("schedule") ?? f.err("hours")}</span>}
          </div>

          <Row label="Машин на годину" error={f.err("throughput_per_hour")} hint="Скільки машин точка обслуговує за годину — для електронної черги">
            {text("throughput_per_hour", { inputMode: "numeric", maxLength: 3 })}
          </Row>
          <Row label="Режим черги" error={f.err("queue_mode")}>
            <select className="field" value={str(v.queue_mode as string)} onChange={(e) => f.set("queue_mode", e.target.value)}>
              {QUEUE_MODE.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Row>
          <Row label="Запис у чергу">
            <label className="flex items-center gap-1.5 pt-1">
              <input type="checkbox" checked={!!v.queue_required} onChange={(e) => f.set("queue_required", e.target.checked)} /> обов’язковий
            </label>
          </Row>
          <Row label="Рамп / постів" error={f.err("ramps")}>{text("ramps", { inputMode: "numeric", maxLength: 3 })}</Row>
          <Row label="Автомобільні ваги" error={f.err("has_scales") ?? f.err("scales_max_t")}>
            <span className="flex items-center gap-3 pt-1">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={!!v.has_scales} onChange={(e) => f.set("has_scales", e.target.checked)} /> є
              </label>
              {v.has_scales && (
                <span className="flex items-center gap-1.5">до <input className="field w-20" inputMode="numeric" value={str(v.scales_max_t as string)} onChange={(e) => f.set("scales_max_t", e.target.value)} /> т</span>
              )}
            </span>
          </Row>
        </div>
      </div>
    </Dialog>
  );
}
