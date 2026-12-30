"use client";

/* Карта доступних замовлень (як на DimRia): мітка в точці завантаження з сумою заявки.
   Близькі мітки групуються власним кодом (без пакетів): мітки ділимо на клітинки CELL×CELL пікселів
   за поточного масштабу; у клітинці кілька міток — одне коло з кількістю. Перераховуємо лише після
   зміни масштабу, тож сотні й тисячі замовлень не гальмують карту. */

import { useCallback, useEffect, useRef, useState } from "react";
import { loadLeaflet, type L } from "@/lib/leaflet";
import { GestureHint, useTwoFingerPan } from "./mapGestures";
import { pinPrice } from "./MarketBits";
import type { MarketPin } from "@/lib/types";

const CELL = 64;
const UKRAINE: [number, number] = [48.6, 31.2];
const PLUM = "#5f3f58";
const TEAL = "#00777d";

/** path — лінія доріг із сервісу маршрутів; порожня — малюємо пунктир по прямій. */
export type MarketRoute = { from: { lat: number; lng: number }; to: { lat: number; lng: number }; km: number; path: [number, number][] };
export type MarketCenter = { lat: number; lng: number; radiusKm: number | null };

const esc = (s: string) => s.replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]!);

function pinLabel(p: MarketPin): string {
  return p.price != null ? pinPrice(p.price, p.unit) : "запит цін";
}

/** Мітка-«ціна»: прямокутник зі стрілкою вниз, вістря — точно в точці завантаження. */
function priceIcon(Lf: L, text: string, active: boolean, mine: boolean) {
  const bg = active ? PLUM : "#fff";
  const fg = active ? "#fff" : PLUM;
  const border = mine ? TEAL : PLUM;
  const html =
    `<div style="position:absolute;left:0;top:0;transform:translate(-50%,calc(-100% - 6px));white-space:nowrap;` +
    `background:${bg};color:${fg};border:2px solid ${border};border-radius:6px;padding:1px 6px;font:600 12px/18px Segoe UI,Roboto,Arial,sans-serif;` +
    `box-shadow:0 1px 4px #0005;cursor:pointer">${esc(text)}${mine ? " ✓" : ""}` +
    `<span style="position:absolute;left:50%;bottom:-7px;margin-left:-6px;width:0;height:0;border:6px solid transparent;border-bottom:0;border-top-color:${border}"></span></div>`;
  return Lf.divIcon({ html, className: "", iconSize: [0, 0], iconAnchor: [0, 0] });
}

function clusterIcon(Lf: L, count: number, active: boolean) {
  const size = count < 10 ? 34 : count < 100 ? 40 : 48;
  const html =
    `<div style="width:${size}px;height:${size}px;border-radius:50%;background:${active ? PLUM : TEAL};color:#fff;` +
    `border:3px solid #fff;box-shadow:0 1px 5px #0006;display:flex;align-items:center;justify-content:center;` +
    `font:700 13px Segoe UI,Roboto,Arial,sans-serif;cursor:pointer">${count}</div>`;
  return Lf.divIcon({ html, className: "", iconSize: [size, size], iconAnchor: [size / 2, size / 2] });
}

function dotIcon(Lf: L, color: string) {
  return Lf.divIcon({
    html: `<div style="width:16px;height:16px;border-radius:50%;background:${color};border:3px solid #fff;box-shadow:0 1px 4px #0007"></div>`,
    className: "",
    iconSize: [16, 16],
    iconAnchor: [8, 8],
  });
}

export default function MarketMap({
  pins,
  selected,
  group,
  route,
  center,
  picking,
  onPick,
  onSelect,
  onGroup,
  bottomInset = 0,
}: {
  pins: MarketPin[];
  selected: number | null;
  group: number[] | null;
  route: MarketRoute | null;
  center: MarketCenter | null;
  /** Режим «вказати центр пошуку»: натиск на карту ставить центр радіуса. */
  picking: boolean;
  onPick: (lat: number, lng: number) => void;
  onSelect: (id: number) => void;
  /** Кілька замовлень з однієї точки — показати їх списком. */
  onGroup: (ids: number[]) => void;
  /** На телефоні знизу відкрита панель деталей: стільки пікселів карти нею закрито. */
  bottomInset?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const gestures = useTwoFingerPan();
  const { attach, detach } = gestures;
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refs = useRef<{ Lf: L; map: L; pins: L; route: L; circle: L } | null>(null);
  const latest = useRef({ pins, selected, group, picking, onPick, onSelect, onGroup, route });

  useEffect(() => {
    latest.current = { pins, selected, group, picking, onPick, onSelect, onGroup, route };
  });

  /** Перемалювати мітки й групи для поточного масштабу. */
  const draw = useCallback(() => {
    const r = refs.current;
    if (!r) return;
    const { Lf, map } = r;
    const { pins: all, selected: sel, group: grp } = latest.current;
    r.pins.clearLayers();
    const zoom = map.getZoom();
    const cells = new Map<string, MarketPin[]>();
    for (const p of all) {
      const pt = map.project([p.lat, p.lng], zoom);
      const key = `${Math.floor(pt.x / CELL)}:${Math.floor(pt.y / CELL)}`;
      const list = cells.get(key);
      if (list) list.push(p);
      else cells.set(key, [p]);
    }
    const inGroup = new Set(grp ?? []);
    for (const items of cells.values()) {
      if (items.length === 1) {
        const p = items[0];
        Lf.marker([p.lat, p.lng], {
          icon: priceIcon(Lf, pinLabel(p), p.id === sel || inGroup.has(p.id), p.mine),
          zIndexOffset: p.id === sel ? 1000 : 0,
          keyboard: true,
          title: `Замовлення №${p.number}: ${p.cargo}`,
        })
          .on("click", () => latest.current.onSelect(p.id))
          .addTo(r.pins);
        continue;
      }
      const lat = items.reduce((s, p) => s + p.lat, 0) / items.length;
      const lng = items.reduce((s, p) => s + p.lng, 0) / items.length;
      const samePoint = items.every((p) => p.point === items[0].point);
      const active = items.some((p) => p.id === sel || inGroup.has(p.id));
      Lf.marker([lat, lng], { icon: clusterIcon(Lf, items.length, active), title: `Замовлень тут: ${items.length}` })
        .on("click", () => {
          const ids = items.map((p) => p.id);
          if (samePoint || map.getZoom() >= map.getMaxZoom() - 1) {
            latest.current.onGroup(ids);
            return;
          }
          map.fitBounds(Lf.latLngBounds(items.map((p) => [p.lat, p.lng])), { padding: [50, 50], maxZoom: 13 });
        })
        .addTo(r.pins);
    }
  }, []);

  // Карта створюється один раз
  useEffect(() => {
    let alive = true;
    let map: L = null;
    loadLeaflet()
      .then((Lf) => {
        if (!alive || !box.current) return;
        map = Lf.map(box.current, { scrollWheelZoom: true, zoomControl: true });
        attach(map, wrap.current); // на телефоні — двома пальцями
        Lf.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 18,
          // карта й центри населених пунктів (радіус пошуку) — з OpenStreetMap, ліцензія ODbL
          attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">учасники OpenStreetMap</a> — карта й центри населених пунктів',
        }).addTo(map);
        map.setView(UKRAINE, 6);
        refs.current = {
          Lf,
          map,
          circle: Lf.layerGroup().addTo(map),
          route: Lf.layerGroup().addTo(map),
          pins: Lf.layerGroup().addTo(map),
        };
        map.on("zoomend", draw);
        map.on("click", (e: { latlng: { lat: number; lng: number } }) => {
          if (latest.current.picking) latest.current.onPick(Math.round(e.latlng.lat * 1e5) / 1e5, Math.round(e.latlng.lng * 1e5) / 1e5);
        });
        setReady(true);
      })
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
      detach();
      if (map) map.remove();
      refs.current = null;
    };
  }, [attach, detach, draw]);

  // Нові мітки (інші фільтри) — показати всі
  useEffect(() => {
    const r = refs.current;
    if (!ready || !r) return;
    draw();
    // Відкрито маршрут (напр. перехід зі сповіщення) — не збиваємо його показом усіх міток
    if (pins.length && !latest.current.route) r.map.fitBounds(r.Lf.latLngBounds(pins.map((p) => [p.lat, p.lng])), { padding: [40, 40], maxZoom: 11 });
  }, [pins, ready, draw]);

  // Вибрана мітка чи група — лише перемалювати
  useEffect(() => {
    if (ready) draw();
  }, [selected, group, ready, draw]);

  // Маршрут: лінія доріг від завантаження до вивантаження (або пунктир по прямій, якщо маршрут невідомий)
  useEffect(() => {
    const r = refs.current;
    if (!ready || !r) return;
    r.route.clearLayers();
    if (!route) return;
    const { Lf, map } = r;
    const a: [number, number] = [route.from.lat, route.from.lng];
    const b: [number, number] = [route.to.lat, route.to.lng];
    const road = route.path.length > 1;
    const line = road ? route.path : [a, b];
    Lf.polyline(line, road ? { color: PLUM, weight: 5, opacity: 0.85 } : { color: PLUM, weight: 4, opacity: 0.85, dashArray: "8 8" }).addTo(r.route);
    const mid = road ? route.path[Math.floor(route.path.length / 2)] : [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    Lf.marker(a, { icon: dotIcon(Lf, PLUM), interactive: false }).addTo(r.route);
    Lf.marker(b, { icon: dotIcon(Lf, TEAL), title: "Вивантаження" }).addTo(r.route);
    Lf.marker(mid, {
      interactive: false,
      icon: Lf.divIcon({
        html: `<div style="position:absolute;transform:translate(-50%,-50%);white-space:nowrap;background:#fffffff0;border-radius:4px;padding:1px 6px;font:600 12px Segoe UI,Roboto,Arial,sans-serif;color:#333;box-shadow:0 1px 3px #0004">${esc(`${Math.round(route.km).toLocaleString("uk-UA")} км ${road ? "дорогами" : "по прямій"}`)}</div>`,
        className: "",
        iconSize: [0, 0],
      }),
    }).addTo(r.route);
    map.fitBounds(Lf.latLngBounds(line), { paddingTopLeft: [40, 40], paddingBottomRight: [40, 40 + bottomInset], maxZoom: 11 });
  }, [route, ready, bottomInset]);

  // Центр і радіус пошуку
  useEffect(() => {
    const r = refs.current;
    if (!ready || !r) return;
    r.circle.clearLayers();
    if (!center) return;
    const { Lf } = r;
    Lf.marker([center.lat, center.lng], { icon: dotIcon(Lf, "#d97706"), interactive: false }).addTo(r.circle);
    if (center.radiusKm) {
      Lf.circle([center.lat, center.lng], {
        radius: center.radiusKm * 1000,
        color: "#d97706",
        weight: 2,
        fillOpacity: 0.06,
        interactive: false,
      }).addTo(r.circle);
    }
  }, [center, ready]);

  return (
    <div ref={wrap} className="relative h-full min-h-[260px] overflow-hidden rounded border border-line">
      <div ref={box} className="h-full w-full" style={picking ? { cursor: "crosshair" } : undefined} aria-label="Карта доступних замовлень" />
      {picking && (
        <p className="pointer-events-none absolute inset-x-0 top-2 z-[1000] mx-auto w-fit rounded bg-amber-100 px-3 py-1 text-[13px] text-amber-950 shadow">
          Натисніть на карті місце — центр пошуку
        </p>
      )}
      <GestureHint show={gestures.hint} />
      {error && <p className="absolute inset-0 flex items-center justify-center bg-white/80 text-red-700">{error}</p>}
    </div>
  );
}
