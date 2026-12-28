"use client";

import { Dialog, Problem, Row, useForm, type FormValues } from "@/components/FormKit";
import MapPicker from "@/components/MapPicker";
import { POINT_KIND, POINT_USE } from "@/lib/choices";
import type { Company, Point } from "@/lib/types";

const str = (v: string | number | null | undefined) => (v == null ? "" : String(v));
const num = (v: unknown) => (v === "" || v == null ? null : Number(String(v).replace(",", ".")));

/** Які призначення доступні компанії: завантаження — відправнику, вивантаження — одержувачу. */
function usesFor(company: Company) {
  return POINT_USE.filter((u) =>
    u.value === "loading" ? company.is_shipper : u.value === "unloading" ? company.is_consignee : company.is_shipper && company.is_consignee,
  );
}

/** В-1 / О-1. Точка завантаження чи вивантаження: дані для водіїв і місце на карті. */
export default function PointForm({
  item,
  company,
  onClose,
  onSaved,
}: {
  item?: Point;
  company: Company;
  onClose: () => void;
  onSaved: () => void;
}) {
  const uses = usesFor(company);
  const f = useForm<FormValues>({
    name: str(item?.name), kind: str(item?.kind), use: item?.use ?? uses[0]?.value ?? "", address: str(item?.address),
    lat: str(item?.lat), lng: str(item?.lng), entrance_note: str(item?.entrance_note), hours: str(item?.hours),
    ramps: str(item?.ramps ?? 1), has_scales: item?.has_scales ?? true, scales_max_t: str(item?.scales_max_t),
    contact_name: str(item?.contact_name), contact_phone: str(item?.contact_phone),
    queue_required: item?.queue_required ?? false,
  });
  const v = f.values;
  const text = (name: string, extra: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <input className="field" value={str(v[name] as string)} onChange={(e) => f.set(name, e.target.value)} {...extra} />
  );

  async function run(override?: FormValues) {
    const path = item ? `points/${item.id}/edit` : "points/new";
    const body = override ?? (item ? v : { ...v, company: company.id });
    if (await f.submit(path, body)) onSaved();
  }

  return (
    <Dialog wide title={item ? item.name : "Нова точка"} onClose={onClose}
      footer={
        <>
          <button className="btn" disabled={f.busy} onClick={() => run()}>{f.busy ? "Зберігаю…" : "Зберегти"}</button>
          <button className="btn-secondary" disabled={f.busy} onClick={onClose}>Скасувати</button>
          {item && (
            <button className="btn-secondary ml-auto" disabled={f.busy}
              onClick={() => window.confirm(item.is_active ? `Позначити «${item.name}» як таку, що не працює? У нових замовленнях її не можна буде вибрати.` : `Знову відкрити «${item.name}»?`) && run({ is_active: !item.is_active })}>
              {item.is_active ? "Точка не працює" : "Точка знову працює"}
            </button>
          )}
        </>
      }>
      <Problem text={f.problem} />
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
              {uses.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Row>
          <Row label="Адреса" error={f.err("address")}>{text("address", { maxLength: 300 })}</Row>
          <Row label="Як заїхати" error={f.err("entrance_note")} hint="В’їзд, КПП, де чекати черги">{text("entrance_note", { maxLength: 300 })}</Row>
          <Row label="Години роботи" error={f.err("hours")} hint="Напр. 08:00–20:00, у сезон цілодобово">{text("hours", { maxLength: 200 })}</Row>
          <Row label="Рамп / постів" error={f.err("ramps")}>{text("ramps", { inputMode: "numeric", maxLength: 3 })}</Row>
          <Row label="Автомобільні ваги" error={f.err("has_scales")}>
            <span className="flex items-center gap-3 pt-1">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={!!v.has_scales} onChange={(e) => f.set("has_scales", e.target.checked)} /> є
              </label>
              {v.has_scales && (
                <span className="flex items-center gap-1.5">до <input className="field w-20" inputMode="numeric" value={str(v.scales_max_t as string)} onChange={(e) => f.set("scales_max_t", e.target.value)} /> т</span>
              )}
            </span>
          </Row>
          {f.err("scales_max_t") && <p className="text-[12px] text-red-700">{f.err("scales_max_t")}</p>}
          <Row label="Запис у чергу">
            <label className="flex items-center gap-1.5 pt-1">
              <input type="checkbox" checked={!!v.queue_required} onChange={(e) => f.set("queue_required", e.target.checked)} /> обов’язковий
            </label>
          </Row>
          <Row label="Контактна особа" error={f.err("contact_name")}>{text("contact_name", { maxLength: 150 })}</Row>
          <Row label="Телефон" error={f.err("contact_phone")}>{text("contact_phone", { type: "tel", maxLength: 20, placeholder: "+380…" })}</Row>
        </div>
        <div className="flex flex-col gap-2">
          <span className="label">Місце на карті</span>
          <MapPicker lat={num(v.lat)} lng={num(v.lng)} onPick={(lat, lng) => { f.set("lat", String(lat)); f.set("lng", String(lng)); }} />
          <span className="text-[11px] text-quiet">Клацніть на карті, щоб поставити мітку; мітку можна перетягнути. Коліщатко миші — масштаб.</span>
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
        </div>
      </div>
    </Dialog>
  );
}
