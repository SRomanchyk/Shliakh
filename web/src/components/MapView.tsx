"use client";

import { useEffect, useRef, useState } from "react";
import { loadLeaflet, type L } from "@/lib/leaflet";
import { GestureHint, useTwoFingerPan } from "./mapGestures";

export type MapMarker = {
  lat: number;
  lng: number;
  label: string;
  kind: "loading" | "unloading" | "truck";
  href?: string;
};

const COLOR = { loading: "#5f3f58", unloading: "#00777d", truck: "#d97706" };

function icon(Lf: L, kind: MapMarker["kind"]) {
  const c = COLOR[kind];
  const html =
    kind === "truck"
      ? `<div style="width:26px;height:26px;border-radius:50%;background:${c};border:2px solid #fff;box-shadow:0 1px 4px #0006;display:flex;align-items:center;justify-content:center"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7h11v9H3zM14 10h4l3 3v3h-7"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/></svg></div>`
      : `<div style="width:14px;height:14px;border-radius:50%;background:${c};border:2px solid #fff;box-shadow:0 1px 3px #0006"></div>`;
  const size = kind === "truck" ? 26 : 14;
  return Lf.divIcon({ html, className: "", iconSize: [size, size], iconAnchor: [size / 2, size / 2] });
}

const esc = (s: string) => s.replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]!);

const NO_ROUTE: [number, number][] = [];

/** Карта з точками, машинами, пройденим треком і (за наявності) запланованим маршрутом дорогами. */
export default function MapView({
  markers,
  track = NO_ROUTE,
  route = NO_ROUTE,
  height = 360,
}: {
  markers: MapMarker[];
  track?: [number, number][];
  /** Лінія доріг від завантаження до вивантаження (сервіс маршрутів); порожня — не малюємо. */
  route?: [number, number][];
  height?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const gestures = useTwoFingerPan();
  const { attach, detach } = gestures;

  useEffect(() => {
    let map: L = null;
    let alive = true;
    loadLeaflet()
      .then((Lf) => {
        if (!alive || !box.current) return;
        map = Lf.map(box.current, { scrollWheelZoom: false });
        attach(map, wrap.current); // на телефоні — двома пальцями
        Lf.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 18,
          attribution: "© OpenStreetMap",
        }).addTo(map);
        const bounds: [number, number][] = [];
        if (route.length > 1) {
          Lf.polyline(route, { color: "#5f3f58", weight: 4, opacity: 0.55, dashArray: "6 8" }).addTo(map);
          bounds.push(...route);
        }
        if (track.length > 1) {
          Lf.polyline(track, { color: "#00777d", weight: 4, opacity: 0.8 }).addTo(map);
          bounds.push(...track);
        }
        for (const m of markers) {
          const popup = m.href ? `<a href="${esc(m.href)}">${esc(m.label)}</a>` : esc(m.label);
          Lf.marker([m.lat, m.lng], { icon: icon(Lf, m.kind), zIndexOffset: m.kind === "truck" ? 1000 : 0 })
            .bindTooltip(esc(m.label))
            .bindPopup(popup)
            .addTo(map);
          bounds.push([m.lat, m.lng]);
        }
        if (bounds.length) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 11 });
        else map.setView([48.6, 31.2], 6); // уся Україна
      })
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
      detach();
      if (map) map.remove();
    };
  }, [markers, track, route, attach, detach]);

  return (
    // На телефоні карта не вища за ~60 % екрана, щоб під нею було видно дані рейсу
    <div ref={wrap} className="relative overflow-hidden rounded border border-line" style={{ height: `clamp(220px, 60dvh, ${height}px)` }}>
      <div ref={box} className="h-full w-full" aria-label="Карта" />
      <GestureHint show={gestures.hint} />
      {error && <p className="absolute inset-0 flex items-center justify-center bg-white/80 text-red-700">{error}</p>}
    </div>
  );
}
