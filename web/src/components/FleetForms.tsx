"use client";

import { Dialog, Problem, Row, ScanInput, useForm, type FormValues } from "@/components/FormKit";
import { OWNERSHIP, TRAILER_KIND, useCatalog, withCurrent, type Choice } from "@/lib/choices";
import type { Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling } from "@/lib/types";

type Props<T> = { item?: T; carrierId: number; onClose: () => void; onSaved: () => void };
type Form = ReturnType<typeof useForm<FormValues>>;

const str = (v: string | number | null | undefined) => (v == null ? "" : String(v));

function Select({ value, options, onChange, empty }: { value: string; options: Choice[]; onChange: (v: string) => void; empty?: boolean }) {
  return (
    <select className="field" value={value} onChange={(e) => onChange(e.target.value)}>
      {empty && <option value="">— оберіть —</option>}
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );
}

function Text({ f, name, ...rest }: { f: Form; name: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return <input className="field" value={str(f.values[name] as string)} onChange={(e) => f.set(name, e.target.value)} {...rest} />;
}

/** Кнопки внизу форми: зберегти, вивести з експлуатації / повернути, скасувати. */
function Footer({ f, busyLabel = "Зберігаю…", onSave, onClose, activeToggle }: {
  f: Form;
  busyLabel?: string;
  onSave: () => void;
  onClose: () => void;
  activeToggle?: { active: boolean; name: string; run: () => void };
}) {
  return (
    <>
      <button className="btn" disabled={f.busy} onClick={onSave}>{f.busy ? busyLabel : "Зберегти"}</button>
      <button className="btn-secondary" disabled={f.busy} onClick={onClose}>Скасувати</button>
      {activeToggle && (
        <button className="btn-secondary ml-auto" disabled={f.busy}
          onClick={() => {
            const q = activeToggle.active
              ? `Вивести ${activeToggle.name} з експлуатації? Запис залишиться в історії, але його не можна буде призначати на рейси.`
              : `Повернути ${activeToggle.name} в роботу?`;
            if (window.confirm(q)) activeToggle.run();
          }}>
          {activeToggle.active ? "Вивести з експлуатації" : "Повернути в роботу"}
        </button>
      )}
    </>
  );
}

/** Спільне для тягача й причепа: свідоцтво про реєстрацію й право власності. */
function VehicleDocs({ f, item, kind }: { f: Form; item?: Tractor | Trailer; kind: "tractors" | "trailers" }) {
  const scanHref = (field: string) => (item ? `/api/${kind}/${item.id}/scan/${field}` : undefined);
  return (
    <>
      <h3 className="mt-3 mb-1 text-[13px] font-semibold text-plum">Свідоцтво про реєстрацію ТЗ</h3>
      <Row label="Серія й номер" error={f.err("reg_cert_number")} hint="Напр. САА 512734">
        <Text f={f} name="reg_cert_number" maxLength={20} />
      </Row>
      <Row label="Скан свідоцтва" error={f.err("reg_cert_scan")}>
        <ScanInput has={!!item?.has_reg_cert_scan} href={scanHref("reg_cert_scan")} onChange={(file) => f.setFile("reg_cert_scan", file)} />
      </Row>
      <h3 className="mt-3 mb-1 text-[13px] font-semibold text-plum">Право власності або користування</h3>
      <Row label="Право" error={f.err("ownership")}>
        <Select value={str(f.values.ownership as string)} options={OWNERSHIP} onChange={(v) => f.set("ownership", v)} />
      </Row>
      <Row label="Документ" error={f.err("ownership_doc")} hint="Для лізингу й оренди — номер і дата договору">
        <Text f={f} name="ownership_doc" maxLength={200} />
      </Row>
      <Row label="Право діє до" error={f.err("ownership_valid_to")}>
        <Text f={f} name="ownership_valid_to" type="date" />
      </Row>
      <Row label="Скан документа права" error={f.err("ownership_scan")}>
        <ScanInput has={!!item?.has_ownership_scan} href={scanHref("ownership_scan")} onChange={(file) => f.setFile("ownership_scan", file)} />
      </Row>
    </>
  );
}

function vehicleValues(v?: Tractor | Trailer): FormValues {
  return {
    make_model: str(v?.make_model), plate: str(v?.plate), year: str(v?.year),
    reg_cert_number: str(v?.reg_cert_number), ownership: v?.ownership ?? "own",
    ownership_doc: str(v?.ownership_doc), ownership_valid_to: str(v?.ownership_valid_to),
  };
}

/** Зберегти й закрити; для нового запису — від імені своєї компанії-перевізника. */
async function save(f: Form, kind: string, id: number | undefined, carrierId: number, onSaved: () => void, override?: FormValues) {
  const path = id ? `${kind}/${id}/edit` : `${kind}/new`;
  const ok = override
    ? await f.submit(path, override)
    : await f.submit(path, id ? f.values : { ...f.values, carrier: carrierId }, true);
  if (ok) onSaved();
}

/** А-1. Тягач. */
export function TractorForm({ item, carrierId, onClose, onSaved }: Props<Tractor>) {
  const f = useForm<FormValues>({ ...vehicleValues(item), vin: str(item?.vin) });
  const run = (o?: FormValues) => save(f, "tractors", item?.id, carrierId, onSaved, o);
  return (
    <Dialog title={item ? `Тягач ${item.plate}` : "Новий тягач"} onClose={onClose}
      footer={<Footer f={f} onSave={() => run()} onClose={onClose}
        activeToggle={item && !item.archived_at ? { active: item.is_active, name: `тягач ${item.plate}`, run: () => run({ is_active: !item.is_active }) } : undefined} />}>
      <Problem text={f.problem} />
      <Row label="Марка й модель" error={f.err("make_model")}><Text f={f} name="make_model" maxLength={100} placeholder="DAF XF 480" /></Row>
      <Row label="Держномер" error={f.err("plate")} hint="Кирилицею чи латиницею, напр. ВН 2731 ЕК"><Text f={f} name="plate" maxLength={12} /></Row>
      <Row label="VIN" error={f.err("vin")} hint="17 символів"><Text f={f} name="vin" maxLength={17} /></Row>
      <Row label="Рік випуску" error={f.err("year")}><Text f={f} name="year" inputMode="numeric" maxLength={4} /></Row>
      <VehicleDocs f={f} item={item} kind="tractors" />
    </Dialog>
  );
}

/** А-2. Причіп або напівпричіп. Тип кузова визначає, які замовлення бачить перевізник. */
export function TrailerForm({ item, carrierId, onClose, onSaved }: Props<Trailer>) {
  const f = useForm<FormValues>({
    ...vehicleValues(item), kind: item?.kind ?? "semi", body: str(item?.body), capacity_t: str(item?.capacity_t),
    volume_m3: str(item?.volume_m3), vin: str(item?.vin),
  });
  const run = (o?: FormValues) => save(f, "trailers", item?.id, carrierId, onSaved, o);
  const catalog = useCatalog();
  const bodies = withCurrent(catalog?.bodies ?? [], item?.body, item?.body_display);
  return (
    <Dialog title={item ? `Причіп ${item.plate}` : "Новий причіп"} onClose={onClose}
      footer={<Footer f={f} onSave={() => run()} onClose={onClose}
        activeToggle={item && !item.archived_at ? { active: item.is_active, name: `причіп ${item.plate}`, run: () => run({ is_active: !item.is_active }) } : undefined} />}>
      <Problem text={f.problem} />
      <Row label="Марка й модель" error={f.err("make_model")}><Text f={f} name="make_model" maxLength={100} placeholder="Schmitz S.KI" /></Row>
      <Row label="Держномер" error={f.err("plate")}><Text f={f} name="plate" maxLength={12} /></Row>
      <Row label="Вид" error={f.err("kind")}>
        <Select value={str(f.values.kind as string)} options={TRAILER_KIND} onChange={(v) => f.set("kind", v)} />
      </Row>
      <Row label="Тип кузова" error={f.err("body")}>
        <Select value={str(f.values.body as string)} options={bodies} onChange={(v) => f.set("body", v)} empty />
      </Row>
      <Row label="Вантажопідйомність, т" error={f.err("capacity_t")}><Text f={f} name="capacity_t" inputMode="decimal" /></Row>
      <Row label="Об’єм, м³" error={f.err("volume_m3")}><Text f={f} name="volume_m3" inputMode="decimal" /></Row>
      <Row label="VIN / заводський номер" error={f.err("vin")}><Text f={f} name="vin" maxLength={30} /></Row>
      <Row label="Рік випуску" error={f.err("year")}><Text f={f} name="year" inputMode="numeric" maxLength={4} /></Row>
      <VehicleDocs f={f} item={item} kind="trailers" />
    </Dialog>
  );
}

const parseCategories = (value: string) => value.toUpperCase().split(/[\s,;]+/).filter(Boolean);

/** Категорії посвідчення з довідника оператора; зберігаються рядком «C, CE», як і раніше. */
function CategoryPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const catalog = useCatalog();
  const chosen = parseCategories(value);
  const options = catalog?.license_categories ?? [];
  // Категорії водія, яких уже немає серед активних, лишаються видимими, щоб їх можна було зняти.
  const all = [...options, ...chosen.filter((c) => !options.some((o) => o.value === c)).map((c) => ({ value: c, label: c }))];
  const toggle = (code: string) => {
    const next = chosen.includes(code) ? chosen.filter((c) => c !== code) : [...chosen, code];
    onChange(all.map((o) => o.value).filter((c) => next.includes(c)).join(", "));
  };
  if (!catalog) return <p className="text-[12px] text-quiet">Завантаження категорій…</p>;
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1">
      {all.map((o) => (
        <label key={o.value} title={o.label} className="inline-flex items-center gap-1 text-[13px]">
          <input type="checkbox" checked={chosen.includes(o.value)} onChange={() => toggle(o.value)} />
          {o.value}
        </label>
      ))}
    </div>
  );
}

/** А-3. Водій з посвідченням на право керування. */
export function DriverForm({ item, carrierId, onClose, onSaved }: Props<Driver>) {
  const f = useForm<FormValues>({
    last_name: str(item?.last_name), first_name: str(item?.first_name), middle_name: str(item?.middle_name),
    phone: str(item?.phone), license_number: str(item?.license_number), license_categories: str(item?.license_categories),
    license_valid_to: str(item?.license_valid_to), medical_valid_to: str(item?.medical_valid_to),
  });
  const run = (o?: FormValues) => save(f, "drivers", item?.id, carrierId, onSaved, o);
  return (
    <Dialog title={item ? item.full_name : "Новий водій"} onClose={onClose}
      footer={<Footer f={f} onSave={() => run()} onClose={onClose}
        activeToggle={item && { active: item.is_active, name: `водія ${item.full_name}`, run: () => run({ is_active: !item.is_active }) }} />}>
      <Problem text={f.problem} />
      <Row label="Прізвище" error={f.err("last_name")}><Text f={f} name="last_name" maxLength={100} /></Row>
      <Row label="Ім’я" error={f.err("first_name")}><Text f={f} name="first_name" maxLength={100} /></Row>
      <Row label="По батькові" error={f.err("middle_name")}><Text f={f} name="middle_name" maxLength={100} /></Row>
      <Row label="Телефон" error={f.err("phone")}
        hint={`Водій може входити сам на ${typeof window === "undefined" ? "" : window.location.host}/driver за цим номером і кодом з SMS. Один номер — один водій.`}>
        <Text f={f} name="phone" type="tel" maxLength={20} placeholder="+380…" />
      </Row>
      <h3 className="mt-3 mb-1 text-[13px] font-semibold text-plum">Посвідчення водія</h3>
      <Row label="Серія й номер" error={f.err("license_number")} hint="Напр. ВХК 418230"><Text f={f} name="license_number" maxLength={20} /></Row>
      <Row label="Категорії" error={f.err("license_categories")} hint="Для тягача з напівпричепом потрібна CE">
        <CategoryPicker value={str(f.values.license_categories as string)} onChange={(v) => f.set("license_categories", v)} />
      </Row>
      <Row label="Дійсне до" error={f.err("license_valid_to")}><Text f={f} name="license_valid_to" type="date" /></Row>
      <Row label="Скан посвідчення" error={f.err("license_scan")}>
        <ScanInput has={!!item?.has_license_scan} href={item ? `/api/drivers/${item.id}/scan/license_scan` : undefined}
          onChange={(file) => f.setFile("license_scan", file)} />
      </Row>
      <Row label="Медична довідка до" error={f.err("medical_valid_to")}><Text f={f} name="medical_valid_to" type="date" /></Row>
    </Dialog>
  );
}

/** А-4. Водій на тягачі або причіп на тягачі на період «з … по …». */
export function LinkForm({
  kind,
  item,
  tractors,
  others,
  onClose,
  onSaved,
}: {
  kind: "driver-assignments" | "trailer-couplings";
  item?: DriverAssignment | TrailerCoupling;
  tractors: Tractor[];
  others: Choice[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const side = kind === "driver-assignments" ? "driver" : "trailer";
  const sideLabel = side === "driver" ? "Водій" : "Причіп";
  const f = useForm<FormValues>({
    tractor: "", [side]: "",
    date_from: item?.date_from ?? new Date().toISOString().slice(0, 10), date_to: str(item?.date_to), note: str(item?.note),
  });
  const title = side === "driver" ? "Водій на тягачі" : "Причіп на тягачі";

  async function run() {
    const body = item
      ? { date_from: f.values.date_from, date_to: f.values.date_to, note: f.values.note }
      : f.values;
    if (await f.submit(item ? `${kind}/${item.id}/edit` : `${kind}/new`, body)) onSaved();
  }

  const otherName = item ? ("driver_name" in item ? item.driver_name : item.trailer_plate) : "";
  return (
    <Dialog title={item ? `${title}: ${item.tractor_plate}` : title} onClose={onClose}
      footer={<Footer f={f} onSave={run} onClose={onClose} />}>
      <Problem text={f.problem} />
      {item ? (
        <>
          <Row label="Тягач"><span className="pt-1.5 font-semibold">{item.tractor_plate}</span></Row>
          <Row label={sideLabel} hint="Щоб змінити — створіть нову прив’язку з потрібної дати"><span className="pt-1.5">{otherName}</span></Row>
        </>
      ) : (
        <>
          <Row label="Тягач" error={f.err("tractor")}>
            <Select value={str(f.values.tractor as string)} empty onChange={(v) => f.set("tractor", v)}
              options={tractors.filter((t) => t.is_active).map((t) => ({ value: String(t.id), label: `${t.plate} ${t.make_model}` }))} />
          </Row>
          <Row label={sideLabel} error={f.err(side)}>
            <Select value={str(f.values[side] as string)} empty onChange={(v) => f.set(side, v)} options={others} />
          </Row>
        </>
      )}
      <Row label="З" error={f.err("date_from")} hint={item ? undefined : "Попередня відкрита прив’язка цього тягача (і водія чи причепа) закриється днем раніше"}>
        <Text f={f} name="date_from" type="date" />
      </Row>
      <Row label="По" error={f.err("date_to")} hint="Порожньо — діє досі">
        <Text f={f} name="date_to" type="date" />
      </Row>
      <Row label="Примітка" error={f.err("note")}><Text f={f} name="note" maxLength={200} /></Row>
    </Dialog>
  );
}
