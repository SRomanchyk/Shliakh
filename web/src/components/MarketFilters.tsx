"use client";

import { useState } from "react";
import { api, ApiError, useApi, useDebounced, withParams } from "@/lib/api";
import type { MarketFilterParams, Point, SavedSearch, Territory } from "@/lib/types";

type Catalog = {
  cargo_types: { id: number; name: string }[];
  bodies: { value: string; label: string }[];
};

type LatLng = { lat: number; lng: number };

/** Назви для показу вибраних значень (область, центр радіуса), поки списки не завантажені.
 *  load_area_center — координати обраної одиниці (з OSM): тоді радіус рахується від неї без кліку на карті. */
export type FilterLabels = { load_area?: string; unload_area?: string; center?: string; load_area_center?: LatLng | null };

const coordsOf = (t?: Territory): LatLng | null => (t && t.lat != null && t.lng != null ? { lat: Number(t.lat), lng: Number(t.lng) } : null);

export const RADII = [10, 25, 50, 100, 150, 200, 300];

export function activeCount(f: MarketFilterParams): number {
  return [f.q, f.date_from || f.date_to, f.load_area, f.unload_area, f.cargo_type, f.body, (f.lat || f.load_area) && f.radius_km]
    .filter(Boolean).length;
}

/** Область → громада → населений пункт завантаження (КАТОТТГ) або пошук за назвою.
 *  Вибране значення — найглибший рівень: область, громада чи населений пункт. */
function AreaPicker({
  value,
  label,
  onChange,
}: {
  value: string;
  label: string;
  onChange: (id: string, label: string, center: LatLng | null) => void;
}) {
  const [oblast, setOblast] = useState("");
  const [hromada, setHromada] = useState("");
  const [query, setQuery] = useState("");
  const q = useDebounced(query.trim(), 300);
  const oblasts = useApi<Territory[]>("territories");
  const hromadas = useApi<Territory[]>(oblast ? withParams("territories", { oblast }) : null);
  const settlements = useApi<Territory[]>(hromada ? withParams("territories", { parent: hromada }) : null);
  const found = useApi<Territory[]>(q.length >= 2 ? withParams("territories", { q, oblast }) : null);
  const oblastObj = oblasts.data?.find((o) => String(o.id) === oblast);
  const hromadaObj = hromadas.data?.find((h) => String(h.id) === hromada);
  // Значення задано ззовні (збережений пошук) — показуємо назвою, без списків
  const external = value && value !== oblast && value !== hromada && !settlements.data?.some((t) => String(t.id) === value);

  if (external && label) {
    return (
      <span className="flex items-center gap-2 rounded border border-line bg-neutral-50 px-2 py-1 text-[13px]">
        <span className="min-w-0 flex-1">{label}</span>
        <button type="button" className="text-[12px] text-quiet hover:text-neutral-900" onClick={() => onChange("", "", null)}>×</button>
      </span>
    );
  }
  return (
    <span className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-[repeat(3,minmax(0,11rem))_minmax(0,14rem)]">
      <select className="field" aria-label="Область завантаження" value={oblast} onChange={(e) => {
        const o = oblasts.data?.find((x) => String(x.id) === e.target.value);
        setOblast(e.target.value);
        setHromada("");
        onChange(e.target.value, o?.label ?? "", coordsOf(o));
      }}>
        <option value="">усі області</option>
        {oblasts.data?.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
      </select>
      {oblastObj?.category !== "K" && (
        <select className="field" aria-label="Громада завантаження" value={hromada} disabled={!oblast} onChange={(e) => {
          const h = hromadas.data?.find((x) => String(x.id) === e.target.value);
          setHromada(e.target.value);
          onChange(e.target.value || oblast, h ? `${h.label}, ${oblastObj?.label ?? ""}` : oblastObj?.label ?? "",
            coordsOf(h ?? oblastObj));
        }}>
          <option value="">уся область</option>
          {hromadas.data?.map((h) => <option key={h.id} value={h.id}>{h.label}</option>)}
        </select>
      )}
      {oblastObj?.category !== "K" && (
        <select className="field" aria-label="Населений пункт завантаження" disabled={!hromada}
          value={settlements.data?.some((t) => String(t.id) === value) ? value : ""}
          onChange={(e) => {
            const t = settlements.data?.find((x) => String(x.id) === e.target.value);
            onChange(e.target.value || hromada, t ? t.full_label : hromadaObj?.label ?? "", coordsOf(t ?? hromadaObj));
          }}>
          <option value="">уся громада</option>
          {settlements.data?.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
        </select>
      )}
      <span className="relative">
        <input className="field w-full" type="search" placeholder="або назва: Мачухи, Кременчук…" value={query}
          aria-label="Пошук населеного пункту завантаження" onChange={(e) => setQuery(e.target.value)} />
        {q.length >= 2 && found.data && (
          <ul className="absolute z-[1200] mt-0.5 max-h-56 w-full min-w-64 overflow-y-auto rounded border border-line bg-white shadow">
            {found.data.length === 0 && <li className="px-2 py-1.5 text-quiet">Нічого не знайдено</li>}
            {found.data.map((t) => (
              <li key={t.id}>
                <button type="button" className="block w-full px-2 py-1.5 text-left hover:bg-neutral-100" onClick={() => {
                  setQuery("");
                  setOblast("");
                  setHromada("");
                  onChange(String(t.id), t.full_label, coordsOf(t));
                }}>
                  {t.full_label}
                </button>
              </li>
            ))}
          </ul>
        )}
      </span>
    </span>
  );
}

/** Центр радіуса: натиск на карті, моє місце (геолокація за згодою) або точка довідника. */
function CenterPicker({
  label,
  hasCenter,
  areaLabel,
  areaHasCoords,
  onPickOnMap,
  onSet,
  onClear,
}: {
  label?: string;
  hasCenter: boolean;
  /** Обрано населений пункт (громаду, область) завантаження: без явного центру радіус — від нього. */
  areaLabel?: string;
  areaHasCoords: boolean;
  onPickOnMap: () => void;
  onSet: (lat: number, lng: number, label: string) => void;
  onClear: () => void;
}) {
  const [problem, setProblem] = useState<string | null>(null);
  const [pointQuery, setPointQuery] = useState("");
  const [showPoints, setShowPoints] = useState(false);
  const pq = useDebounced(pointQuery.trim(), 300);
  const points = useApi<{ results: Point[] }>(showPoints && pq.length >= 2 ? withParams("points/catalog", { q: pq }) : null);

  function myPlace() {
    setProblem(null);
    if (!navigator.geolocation) {
      setProblem("Браузер не вміє визначати місце.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => onSet(Math.round(pos.coords.latitude * 1e5) / 1e5, Math.round(pos.coords.longitude * 1e5) / 1e5, "моє місце"),
      () => setProblem("Не вдалося визначити місце: дозвольте браузеру доступ до геолокації або вкажіть центр на карті."),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 },
    );
  }

  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {hasCenter ? (
        <span className="flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[12px]">
          від: {label || "обране місце"}
          <button type="button" className="text-quiet hover:text-neutral-900" aria-label="Прибрати центр" onClick={onClear}>×</button>
        </span>
      ) : areaLabel && areaHasCoords ? (
        <span className="rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[12px]" title="Центр населеного пункту за OpenStreetMap">
          від: {areaLabel}
        </span>
      ) : (
        <span className="text-[12px] text-quiet">
          {areaLabel ? `для «${areaLabel}» немає координат — вкажіть центр:` : "від:"}
        </span>
      )}
      {(hasCenter || areaHasCoords) && <span className="text-[12px] text-quiet">або</span>}
      <button type="button" className="btn-secondary" onClick={onPickOnMap}>на карті</button>
      <button type="button" className="btn-secondary" onClick={myPlace}>моє місце</button>
      <span className="relative">
        <button type="button" className="btn-secondary" onClick={() => setShowPoints((v) => !v)}>точка довідника</button>
        {showPoints && (
          <span className="absolute right-0 z-[1200] mt-1 flex w-72 flex-col gap-1 rounded border border-line bg-white p-2 shadow sm:left-0 sm:right-auto">
            <input className="field" autoFocus placeholder="Назва чи адреса: Ворскла, Мачухи…" value={pointQuery}
              aria-label="Пошук точки довідника" onChange={(e) => setPointQuery(e.target.value)} />
            {pq.length >= 2 && points.data && (
              <ul className="max-h-56 overflow-y-auto">
                {points.data.results.length === 0 && <li className="px-1 py-1 text-quiet">Нічого не знайдено</li>}
                {points.data.results.map((p) => (
                  <li key={p.id}>
                    <button type="button" className="block w-full px-1 py-1 text-left hover:bg-neutral-100" onClick={() => {
                      onSet(Number(p.lat), Number(p.lng), p.name);
                      setShowPoints(false);
                      setPointQuery("");
                    }}>
                      {p.name}
                      <span className="block text-[11px] text-quiet">{p.address}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </span>
        )}
      </span>
      {problem && <span role="alert" className="w-full text-[12px] text-red-700">{problem}</span>}
    </span>
  );
}

/** Панель фільтрів «Доступних замовлень»: однакова для списку й карти. */
export function MarketFilters({
  value,
  labels,
  rev,
  onChange,
  onPickOnMap,
  onReset,
}: {
  value: MarketFilterParams;
  labels: FilterLabels;
  /** Змінюється, коли фільтри замінено цілком (скинуто, застосовано збережений пошук). */
  rev: number;
  onChange: (patch: MarketFilterParams, labels?: FilterLabels) => void;
  onPickOnMap: () => void;
  onReset: () => void;
}) {
  const catalog = useApi<Catalog>("catalog");
  const oblasts = useApi<Territory[]>("territories");
  return (
    <div className="flex flex-col gap-3 border-b border-line bg-white px-3 py-3 text-[13px]">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)_auto]">
        <Group title="Пошук">
          <input type="search" placeholder="Номер, вантаж, точка, замовник…" aria-label="Пошук замовлень"
            className="field" value={value.q ?? ""} onChange={(e) => onChange({ q: e.target.value })} />
        </Group>
        <Group title="Вантаж">
          <select className="field" aria-label="Вантаж" value={value.cargo_type ?? ""} onChange={(e) => onChange({ cargo_type: e.target.value })}>
            <option value="">усі вантажі</option>
            {catalog.data?.cargo_types.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </Group>
        <Group title="Кузов">
          <select className="field" aria-label="Тип кузова" value={value.body ?? ""} onChange={(e) => onChange({ body: e.target.value })}>
            <option value="">усі кузови автопарку</option>
            {catalog.data?.bodies.map((b) => <option key={b.value} value={b.value}>{b.label}</option>)}
          </select>
        </Group>
        <Group title="Дата завантаження">
          <span className="flex items-center gap-1">
            <input type="date" className="field w-[8.5rem]" aria-label="Завантаження з" value={value.date_from ?? ""}
              onChange={(e) => onChange({ date_from: e.target.value })} />
            <span className="text-quiet">–</span>
            <input type="date" className="field w-[8.5rem]" aria-label="Завантаження по" value={value.date_to ?? ""}
              onChange={(e) => onChange({ date_to: e.target.value })} />
          </span>
        </Group>
      </div>

      <div className="flex flex-wrap items-start gap-x-6 gap-y-2">
        <Group title="Звідки: область, громада, населений пункт">
          <AreaPicker key={`load-${rev}`} value={value.load_area ?? ""} label={labels.load_area ?? ""}
            onChange={(id, label, center) => onChange({ load_area: id }, { load_area: label, load_area_center: center })} />
        </Group>
        <Group title="Радіус від центру">
          <span className="flex flex-wrap items-center gap-1.5">
            <select className="field w-32" aria-label="Радіус від центру, км" value={value.radius_km ?? ""}
              onChange={(e) => {
                onChange({ radius_km: e.target.value });
                // центр — обраний населений пункт (є координати) або натиск на карті
                if (e.target.value && !value.lat && !labels.load_area_center) onPickOnMap();
              }}>
              <option value="">без радіуса</option>
              {RADII.map((r) => <option key={r} value={r}>{r} км</option>)}
            </select>
            {value.radius_km && (
              <CenterPicker label={labels.center} hasCenter={!!value.lat} onPickOnMap={onPickOnMap}
                areaLabel={value.load_area ? labels.load_area : undefined} areaHasCoords={!!(value.load_area && labels.load_area_center)}
                onSet={(lat, lng, label) => onChange({ lat: String(lat), lng: String(lng) }, { center: label })}
                onClear={() => onChange({ lat: "", lng: "" }, { center: "" })} />
            )}
          </span>
        </Group>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <Group title="Куди: область вивантаження">
          <select className="field w-56" aria-label="Область вивантаження" value={value.unload_area ?? ""}
            onChange={(e) => onChange({ unload_area: e.target.value }, {
              unload_area: oblasts.data?.find((o) => String(o.id) === e.target.value)?.label ?? "",
            })}>
            <option value="">усі області</option>
            {oblasts.data?.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
            {value.unload_area && !oblasts.data?.some((o) => String(o.id) === value.unload_area) && (
              <option value={value.unload_area}>{labels.unload_area || "обрано"}</option>
            )}
          </select>
        </Group>
        {activeCount(value) > 0 && (
          <button type="button" className="btn-secondary ml-auto" onClick={onReset}>Скинути фільтри ({activeCount(value)})</button>
        )}
      </div>
    </div>
  );
}

/** Група фільтра: підпис зверху, поле під ним. */
function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <span className="label">{title}</span>
      {children}
    </div>
  );
}

/** Збережені пошуки: зберегти поточні фільтри, застосувати, ввімкнути чи вимкнути сповіщення, видалити. */
export function SavedSearches({
  params,
  onApply,
}: {
  params: MarketFilterParams;
  onApply: (s: SavedSearch) => void;
}) {
  const [open, setOpen] = useState(false);
  const list = useApi<SavedSearch[]>(open ? "market/searches" : null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      list.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="relative">
      <button type="button" className="btn-secondary" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        Збережені пошуки
      </button>
      {open && (
        <div className="absolute right-0 z-[1300] mt-1 flex w-[min(24rem,calc(100vw-1.5rem))] flex-col gap-2 rounded border border-line bg-white p-3 text-[13px] shadow-lg">
          <form className="flex flex-col gap-1.5" onSubmit={(e) => {
            e.preventDefault();
            act(() => api("market/searches", { method: "POST", body: { name, params, notify: true } }).then(() => setName("")));
          }}>
            <span className="font-semibold">Сповіщати про нові замовлення за цими фільтрами</span>
            <span className="flex gap-1.5">
              <input className="field min-w-0 flex-1" placeholder="Назва, напр. «Полтавщина → порти»" value={name}
                aria-label="Назва пошуку" onChange={(e) => setName(e.target.value)} />
              <button className="btn" disabled={busy}>Зберегти</button>
            </span>
            <span className="text-[11px] text-quiet">Сповіщення — у кабінеті й на e-mail, не частіше ніж раз на годину на один пошук.</span>
          </form>
          {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
          {list.data && list.data.length === 0 && <p className="text-quiet">Збережених пошуків ще немає.</p>}
          {list.data && list.data.length > 0 && (
            <ul className="divide-y divide-line border-t border-line">
              {list.data.map((s) => (
                <li key={s.id} className="flex flex-col gap-1 py-2">
                  <span className="flex items-baseline gap-2">
                    <button type="button" className="min-w-0 flex-1 truncate text-left font-semibold text-teal hover:underline"
                      onClick={() => { onApply(s); setOpen(false); }}>
                      {s.name}
                    </button>
                    <span className="text-[12px] whitespace-nowrap text-quiet">відкрито: {s.open_now}</span>
                  </span>
                  <span className="text-[12px] text-quiet">{s.summary}</span>
                  <span className="flex items-center gap-3 text-[12px]">
                    <label className="flex items-center gap-1">
                      <input type="checkbox" checked={s.notify} disabled={busy}
                        onChange={(e) => act(() => api(`market/searches/${s.id}`, { method: "PATCH", body: { notify: e.target.checked } }))} />
                      сповіщати
                    </label>
                    <button type="button" className="ml-auto text-quiet hover:text-red-700" disabled={busy}
                      onClick={() => act(() => api(`market/searches/${s.id}`, { method: "DELETE" }))}>
                      видалити
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </span>
  );
}
