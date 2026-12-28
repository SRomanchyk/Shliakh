"use client";

import { useEffect, useRef, useState } from "react";
import { loadLeaflet, type L } from "@/lib/leaflet";
import { GestureHint, useTwoFingerPan } from "./mapGestures";

const round6 = (n: number) => Math.round(n * 1e6) / 1e6; // сервер зберігає 6 знаків після коми

/** Мітка, яку можна перетягнути; після перетягування повідомляє нові координати. */
function addMarker(Lf: L, map: L, pos: [number, number], onPick: (lat: number, lng: number) => void): L {
  const icon = Lf.divIcon({
    html: '<div style="width:18px;height:18px;border-radius:50%;background:#5f3f58;border:3px solid #fff;box-shadow:0 1px 4px #0008"></div>',
    className: "",
    iconSize: [18, 18],
    iconAnchor: [9, 9],
  });
  const m = Lf.marker(pos, { draggable: true, icon }).addTo(map);
  m.on("dragend", () => {
    const p = m.getLatLng();
    onPick(round6(p.lat), round6(p.lng));
  });
  return m;
}

/** Вибір місця на карті: клік ставить мітку, мітку можна перетягнути. */
export default function MapPicker({
  lat,
  lng,
  onPick,
  height = 300,
}: {
  lat: number | null;
  lng: number | null;
  onPick: (lat: number, lng: number) => void;
  height?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const gestures = useTwoFingerPan();
  const { attach, detach } = gestures;
  const mapRef = useRef<L>(null);
  const markerRef = useRef<L>(null);
  const pickRef = useRef(onPick);
  const startRef = useRef<[number, number] | null>(lat != null && lng != null ? [lat, lng] : null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    pickRef.current = onPick;
  }, [onPick]);

  // Карта створюється один раз
  useEffect(() => {
    let alive = true;
    loadLeaflet()
      .then((Lf) => {
        if (!alive || !box.current) return;
        const map = Lf.map(box.current, { scrollWheelZoom: true });
        attach(map, wrap.current); // на телефоні — двома пальцями; дотик одним пальцем вибирає місце
        Lf.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap" }).addTo(map);
        const start = startRef.current;
        if (start) map.setView(start, 13);
        else map.setView([48.6, 31.2], 6); // уся Україна
        map.on("click", (e: { latlng: { lat: number; lng: number } }) => pickRef.current(round6(e.latlng.lat), round6(e.latlng.lng)));
        mapRef.current = map;
        if (start) markerRef.current = addMarker(Lf, map, start, (a, b) => pickRef.current(a, b));
      })
      .catch((e: Error) => alive && setError(e.message));

    return () => {
      alive = false;
      detach();
      if (mapRef.current) mapRef.current.remove();
      mapRef.current = null;
      markerRef.current = null;
    };
  }, [attach, detach]);

  // Мітка йде за значенням (клік, перетягування або ручне введення координат)
  useEffect(() => {
    const map = mapRef.current;
    const Lf = (window as unknown as { L?: L }).L;
    if (!map || !Lf || lat == null || lng == null || !Number.isFinite(lat) || !Number.isFinite(lng)) return;
    if (markerRef.current) markerRef.current.setLatLng([lat, lng]);
    else markerRef.current = addMarker(Lf, map, [lat, lng], (a, b) => pickRef.current(a, b));
  }, [lat, lng]);

  return (
    <div ref={wrap} className="relative overflow-hidden rounded border border-line" style={{ height: `clamp(220px, 50dvh, ${height}px)` }}>
      <div ref={box} className="h-full w-full cursor-crosshair" aria-label="Карта: клацніть, щоб вибрати місце" />
      <GestureHint show={gestures.hint} />
      {error && <p className="absolute inset-0 flex items-center justify-center bg-white/80 text-red-700">{error}</p>}
    </div>
  );
}
