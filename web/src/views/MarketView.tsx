"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { MarketDetailPanel, MarketGroupList } from "@/components/MarketDetailPanel";
import { activeCount, MarketFilters, SavedSearches, type FilterLabels } from "@/components/MarketFilters";
import MarketMap, { type MarketCenter, type MarketRoute } from "@/components/MarketMap";
import { loadingHours } from "@/components/LoadingWindow";
import {
  Budget, MyOffers, OfferButton, OfferForm, type MarketOrder, type OfferButtonProps,
} from "@/components/MarketBits";
import { RatingBadge } from "@/components/Reviews";
import { ControlPanel, Empty, LoadMore, Loading } from "@/components/ui";
import { useApi, useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtNum, fmtPeriod } from "@/lib/format";
import { useAction } from "@/lib/useAction";
import type { MarketDetail, MarketFilterParams, MarketMapData, SavedSearch } from "@/lib/types";

type Mode = "list" | "map";

/** Телефон і планшет: замовлення — картка; головне (вантаж, маршрут, вільні рейси, бюджет) видно без прокрутки. */
function MarketCard(props: OfferButtonProps & { onDone: () => void; onMap: () => void }) {
  const { o, isOpen, onDone, onMap } = props;
  const pending = o.my_offers.some((f) => f.status === "pending");
  return (
    <li className="flex flex-col overflow-hidden rounded border border-line bg-white">
      <div className="flex flex-col gap-1 p-3">
        <div className="flex items-baseline gap-2">
          <span className="text-[15px] font-semibold">№{o.number}</span>
          <span className="min-w-0 truncate">{o.cargo_name}</span>
          <span className="ml-auto text-[12px] whitespace-nowrap text-quiet">{fmtPeriod(o.date_from, o.date_to)}{loadingHours(o) && `, ${loadingHours(o)}`}</span>
        </div>
        <div>
          {o.loading_point.name} → {o.unloading_point.name}
          {o.distance_km && <span className="text-[12px] text-quiet"> · {o.distance_km} км</span>}
        </div>
        <div className="text-[12px] text-quiet">
          {o.body_display}{o.temperature && `, ${o.temperature}`} · рейс {fmtNum(o.trip_t, 3)} т
        </div>
        <div className="flex flex-wrap items-baseline gap-x-3">
          <span>
            <span className="text-[12px] text-quiet">вільно </span>
            <span className="font-semibold tabular-nums">{o.free_trips} з {o.planned_trips}</span>
          </span>
          <span className="ml-auto whitespace-nowrap">
            <span className="text-[12px] text-quiet">бюджет </span><Budget o={o} />
          </span>
        </div>
        <div className="flex flex-wrap items-baseline gap-x-2 text-[12px] text-quiet">
          {o.customer.title}
          {o.customer_rating && <RatingBadge rating={o.customer_rating} title="Рейтинг замовника: середня оцінка перевізників" />}
        </div>
        {o.my_offers.length > 0 && (
          <div className="text-[12px]">
            <span className="text-quiet">Моя пропозиція: </span>
            <MyOffers o={o} />
          </div>
        )}
        <div className="mt-1 flex items-center justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onMap}>Маршрут на карті</button>
          <OfferButton {...props} />
        </div>
      </div>
      {isOpen && !pending && <OfferForm order={o} onDone={onDone} />}
    </li>
  );
}

/** Параметри для сервера: без порожніх; радіус — лише з центром: явним (lat, lng) або населеним пунктом
 *  завантаження (сервер бере його центр з OpenStreetMap; без координат — радіус ігнорує). */
function serverParams(f: MarketFilterParams, q: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries({ ...f, q })) if (v) out[k] = v;
  if (!(out.lat && out.lng)) {
    delete out.lat;
    delete out.lng;
    if (!out.load_area) delete out.radius_km;
  }
  return out;
}

/** Р-1. Доступні замовлення: опубліковані, з вільними рейсами, під мій тип кузова — списком або на карті. */
export default function MarketView() {
  const [mode, setMode] = useState<Mode>("list");
  const [filters, setFilters] = useState<MarketFilterParams>({});
  const [labels, setLabels] = useState<FilterLabels>({});
  const [rev, setRev] = useState(0);
  const [showFilters, setShowFilters] = useState(false);
  const [picking, setPicking] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [group, setGroup] = useState<number[] | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  const q = useDebounced((filters.q ?? "").trim());
  const params = useMemo(() => serverParams(filters, q), [filters, q]);
  const list = usePagedList<MarketOrder>(mode === "list" ? withParams("market", params) : null);
  const map = useApi<MarketMapData>(mode === "map" ? withParams("market/map", params) : null);
  const detail = useApi<MarketDetail>(selected ? `market/${selected}` : null);
  const withdraw = useAction(list.reload);

  // Перехід зі сповіщення «Нове замовлення за пошуком»: /cabinet/market?order=ID — одразу карта з угодою
  useEffect(() => {
    const id = Number(new URLSearchParams(window.location.search).get("order"));
    if (id > 0) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- адресу сторінки читаємо лише в браузері
      setMode("map");
      setSelected(id);
    }
  }, []);

  const change = useCallback((patch: MarketFilterParams, more?: FilterLabels) => {
    setFilters((f) => ({ ...f, ...patch }));
    if (more) setLabels((l) => ({ ...l, ...more }));
  }, []);

  function reset() {
    setFilters({});
    setLabels({});
    setRev((r) => r + 1);
  }

  function applySaved(s: SavedSearch) {
    setFilters(s.params);
    setLabels({
      load_area: s.labels.load_area,
      unload_area: s.labels.unload_area,
      center: s.params.lat ? "збережений центр" : "",
      load_area_center: s.center?.from_area ? { lat: s.center.lat, lng: s.center.lng } : null,
    });
    setRev((r) => r + 1);
  }

  function showOnMap(id: number) {
    setMode("map");
    setSelected(id);
    setGroup(null);
  }

  const pins = useMemo(() => map.data?.items ?? [], [map.data]);
  const d = detail.data && detail.data.id === selected ? detail.data : null;
  const route = useMemo<MarketRoute | null>(
    () => (d ? {
      from: { lat: Number(d.loading_point.lat), lng: Number(d.loading_point.lng) },
      to: { lat: Number(d.unloading_point.lat), lng: Number(d.unloading_point.lng) },
      km: d.road_km ?? d.straight_km,
      path: d.road_path,
    } : null),
    [d],
  );
  // Коло радіуса: явний центр — одразу; центр населеного пункту — як його зрозумів сервер (map.data.center)
  const serverCenter = map.data?.center;
  const center = useMemo<MarketCenter | null>(() => {
    if (filters.lat && filters.lng) return { lat: Number(filters.lat), lng: Number(filters.lng), radiusKm: Number(filters.radius_km) || null };
    if (serverCenter?.from_area && filters.load_area && filters.radius_km) {
      return { lat: serverCenter.lat, lng: serverCenter.lng, radiusKm: serverCenter.radius_km };
    }
    return null;
  }, [filters.lat, filters.lng, filters.radius_km, filters.load_area, serverCenter]);
  const groupPins = useMemo(() => (group ? pins.filter((p) => group.includes(p.id)) : []), [group, pins]);
  const panelOpen = mode === "map" && (selected !== null || groupPins.length > 0);
  const nFilters = activeCount(filters);

  const rowProps = (o: MarketOrder): OfferButtonProps => ({
    o,
    isOpen: open === o.id,
    onToggle: () => setOpen(open === o.id ? null : o.id),
    onWithdraw: (id) => withdraw.run(`offers/${id}/withdraw`),
    busy: withdraw.busy,
  });
  const rows = list.data ? list.rows : null;

  const toggle = (
    <span className="inline-flex overflow-hidden rounded border border-edge" role="group" aria-label="Вигляд">
      {(["list", "map"] as Mode[]).map((m) => (
        <button key={m} type="button" aria-pressed={mode === m}
          className={`px-3 py-1 text-[13px] pointer-coarse:py-2 ${mode === m ? "bg-plum text-white" : "bg-white hover:bg-neutral-50"}`}
          onClick={() => { setMode(m); setPicking(false); }}>
          {m === "list" ? "Список" : "Карта"}
        </button>
      ))}
    </span>
  );

  return (
    // На телефоні в режимі карти — уся висота екрана під верхньою смугою (h-11)
    <div className={mode === "map" ? "flex h-[calc(100dvh-2.75rem)] flex-col lg:h-[calc(100dvh-2.5rem)]" : ""}>
      <ControlPanel title="Доступні замовлення">
        <span className="hidden text-[12px] text-quiet xl:inline">лише під кузови вашого автопарку</span>
        {toggle}
        <button type="button" className="btn-secondary" aria-expanded={showFilters} onClick={() => setShowFilters((v) => !v)}>
          Фільтри{nFilters > 0 && ` (${nFilters})`}
        </button>
        <SavedSearches params={params} onApply={applySaved} />
      </ControlPanel>
      {showFilters && (
        <MarketFilters value={filters} labels={labels} rev={rev} onChange={change} onReset={reset}
          onPickOnMap={() => { setMode("map"); setPicking(true); }} />
      )}
      {withdraw.error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-800">{withdraw.error}</p>}

      {mode === "list" && (
        <>
          <Loading error={list.error} loading={list.loading && !rows} />
          {rows && (rows.length === 0 ? (
            <Empty>{nFilters ? "Нічого не знайдено за цими фільтрами." : "Зараз немає відкритих замовлень під ваш автопарк."}</Empty>
          ) : (
            <>
              <ul className="grid gap-2 p-2 sm:grid-cols-2 sm:p-3 lg:hidden">
                {rows.map((o) => (
                  <MarketCard key={o.id} {...rowProps(o)} onMap={() => showOnMap(o.id)}
                    onDone={() => { setOpen(null); list.reload(); }} />
                ))}
              </ul>
              <div className="hidden overflow-x-auto lg:block">
                <table className="list min-w-[1050px]">
                  <thead>
                    <tr>
                      <th>№</th><th>Вантаж</th><th>Маршрут</th><th>Період</th><th className="num">Вільно рейсів</th>
                      <th className="num">Бюджет</th><th>Замовник</th><th>Моя пропозиція</th><th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((o) => {
                      const pending = o.my_offers.some((f) => f.status === "pending");
                      return (
                        <Fragment key={o.id}>
                          <tr>
                            <td className="font-semibold">{o.number}</td>
                            <td>
                              {o.cargo_name}
                              <div className="text-[12px] text-quiet">{o.body_display}{o.temperature && `, ${o.temperature}`} · рейс {fmtNum(o.trip_t, 3)} т</div>
                            </td>
                            <td>
                              {o.loading_point.name} → {o.unloading_point.name}
                              <div className="text-[12px] text-quiet">
                                {o.distance_km && `${o.distance_km} км · `}
                                <button type="button" className="text-teal hover:underline" onClick={() => showOnMap(o.id)}>на карті</button>
                              </div>
                            </td>
                            <td className="whitespace-nowrap">
                              {fmtPeriod(o.date_from, o.date_to)}
                              {loadingHours(o) && <div className="text-[12px] text-quiet">{loadingHours(o)}</div>}
                            </td>
                            <td className="num">{o.free_trips} з {o.planned_trips}</td>
                            <td className="num whitespace-nowrap"><Budget o={o} /></td>
                            <td>
                              {o.customer.title}
                              {o.customer_rating && (
                                <div><RatingBadge rating={o.customer_rating} title="Рейтинг замовника: середня оцінка перевізників" /></div>
                              )}
                            </td>
                            <td><MyOffers o={o} /></td>
                            <td className="text-right whitespace-nowrap"><OfferButton {...rowProps(o)} /></td>
                          </tr>
                          {open === o.id && !pending && (
                            <tr>
                              <td colSpan={9} className="p-0">
                                <OfferForm order={o} onDone={() => { setOpen(null); list.reload(); }} />
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <LoadMore shown={rows.length} total={list.count} hasMore={list.hasMore} loading={list.loading} onMore={list.more} />
            </>
          ))}
        </>
      )}

      {mode === "map" && (
        <div className="relative flex min-h-0 flex-1 gap-3 p-0 lg:p-3">
          <div className="relative min-h-0 flex-1">
            <MarketMap
              pins={pins}
              selected={selected}
              group={group}
              route={route}
              center={center}
              picking={picking}
              onPick={(lat, lng) => {
                change({ lat: String(lat), lng: String(lng), radius_km: filters.radius_km || "50" }, { center: "точка на карті" });
                setPicking(false);
                setShowFilters(true);
              }}
              onSelect={(id) => { setSelected(id); setGroup(null); }}
              onGroup={(ids) => { setGroup(ids); setSelected(null); }}
              bottomInset={panelOpen && typeof window !== "undefined" && window.innerWidth < 1024 ? Math.round(window.innerHeight * 0.55) : 0}
            />
            <div className="pointer-events-none absolute top-2 right-2 z-[1000] flex flex-col items-end gap-1">
              {map.loading && <span className="rounded bg-white/90 px-2 py-0.5 text-[12px] shadow">Завантаження…</span>}
              {map.data && (
                <span className="rounded bg-white/90 px-2 py-0.5 text-[12px] shadow">
                  {map.data.count === 0 ? "Нічого не знайдено — змініть фільтри" : `Замовлень на карті: ${map.data.count}`}
                </span>
              )}
              {map.data?.truncated && (
                <span className="rounded bg-amber-100 px-2 py-0.5 text-[12px] text-amber-950 shadow">
                  Показано перші {map.data.limit} — звузьте фільтри (область, дати)
                </span>
              )}
              {map.error && <span className="rounded bg-red-50 px-2 py-0.5 text-[12px] text-red-800 shadow">{map.error.message}</span>}
            </div>
          </div>
          {panelOpen && (
            // Телефон: панель знизу поверх карти; комп'ютер — колонка праворуч
            <aside className="fixed inset-x-0 bottom-0 z-[1400] max-h-[55dvh] overflow-y-auto rounded-t-xl border-t border-line bg-white shadow-[0_-4px_16px_#0003] lg:static lg:z-auto lg:max-h-none lg:w-[400px] lg:shrink-0 lg:rounded lg:border lg:shadow-none">
              {selected !== null ? (
                <MarketDetailPanel
                  key={selected}
                  detail={d}
                  error={detail.error}
                  loading={detail.loading}
                  onClose={() => setSelected(null)}
                  onChanged={() => { detail.reload(); map.reload(); }}
                />
              ) : (
                <MarketGroupList pins={groupPins} onSelect={(id) => setSelected(id)} onClose={() => setGroup(null)} />
              )}
            </aside>
          )}
        </div>
      )}
    </div>
  );
}
