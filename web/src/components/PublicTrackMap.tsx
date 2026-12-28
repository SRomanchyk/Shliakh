"use client";

import { useEffect, useRef, useState } from "react";
import { loadLeaflet, type L } from "@/lib/leaflet";
import { GestureHint, useTwoFingerPan } from "./mapGestures";
import type { PublicTracking } from "@/lib/types";

const esc = (s: string) => s.replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]!);

function pin(Lf: L, color: string) {
  return Lf.divIcon({
    className: "", iconSize: [14, 14], iconAnchor: [7, 7],
    html: `<div style="width:14px;height:14px;border-radius:50%;background:${color};border:2px solid #fff;box-shadow:0 1px 3px #0006"></div>`,
  });
}

function truckIcon(Lf: L) {
  return Lf.divIcon({
    className: "", iconSize: [28, 28], iconAnchor: [14, 14],
    html: `<div style="width:28px;height:28px;border-radius:50%;background:#d97706;border:2px solid #fff;box-shadow:0 1px 4px #0006;display:flex;align-items:center;justify-content:center"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7h11v9H3zM14 10h4l3 3v3h-7"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/></svg></div>`,
  });
}

type Layers = { Lf: L; map: L; track: L; truck: L | null };

/** Карта публічної сторінки трекінгу: маршрут, пройдений трек і машина.
 *  Карта створюється один раз; при оновленні даних змінюються лише трек і машина, масштаб лишається. */
export default function PublicTrackMap({ data }: { data: PublicTracking }) {
  const box = useRef<HTMLDivElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const gestures = useTwoFingerPan();
  const { attach, detach } = gestures;
  const layers = useRef<Layers | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { from, to } = data;

  // Карта й незмінні точки маршруту
  useEffect(() => {
    let alive = true;
    loadLeaflet()
      .then((Lf) => {
        if (!alive || !box.current) return;
        const map = Lf.map(box.current, { scrollWheelZoom: false });
        attach(map, wrap.current); // на телефоні — двома пальцями
        Lf.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 18,
          attribution: "© OpenStreetMap",
        }).addTo(map);
        Lf.marker([from.lat, from.lng], { icon: pin(Lf, "#5f3f58") }).bindTooltip(esc(`Завантаження: ${from.name}`)).addTo(map);
        Lf.marker([to.lat, to.lng], { icon: pin(Lf, "#00777d") }).bindTooltip(esc(`Розвантаження: ${to.name}`)).addTo(map);
        const planned = Lf.polyline([[from.lat, from.lng], [to.lat, to.lng]], { color: "#9ca3af", weight: 2, dashArray: "6 6" }).addTo(map);
        const track = Lf.polyline([], { color: "#00777d", weight: 4, opacity: 0.85 }).addTo(map);
        map.fitBounds(planned.getBounds(), { padding: [30, 30] });
        layers.current = { Lf, map, track, truck: null };
        setReady(true);
      })
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
      detach();
      layers.current?.map.remove();
      layers.current = null;
    };
  }, [from.lat, from.lng, from.name, to.lat, to.lng, to.name, attach, detach]);

  // Трек і машина — після кожного оновлення даних
  useEffect(() => {
    const l = layers.current;
    if (!ready || !l) return;
    l.track.setLatLngs(data.track);
    const last = data.visible && data.track.length ? data.track[data.track.length - 1] : null;
    if (last) {
      if (l.truck) l.truck.setLatLng(last);
      else l.truck = l.Lf.marker(last, { icon: truckIcon(l.Lf), zIndexOffset: 1000 }).bindTooltip(esc(data.tractor)).addTo(l.map);
    } else if (l.truck) {
      l.map.removeLayer(l.truck);
      l.truck = null;
    }
  }, [ready, data.track, data.visible, data.tractor]);

  return (
    <div ref={wrap} className="relative h-[320px] overflow-hidden rounded border border-line md:h-[420px]">
      <div ref={box} className="h-full w-full" aria-label="Карта рейсу" />
      <GestureHint show={gestures.hint} />
      {error && <p className="absolute inset-0 flex items-center justify-center bg-white/80 p-4 text-center text-red-700">{error}</p>}
    </div>
  );
}
