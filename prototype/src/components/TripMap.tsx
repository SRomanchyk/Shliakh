"use client";

import { useEffect, useRef } from "react";
import type { Map as LeafletMap, Marker, Polyline } from "leaflet";
import "leaflet/dist/leaflet.css";
import type { LatLng } from "@/lib/tripView";

type Props = {
  route: LatLng[];
  fromName: string;
  toName: string;
  /** Номер точки маршруту, де зараз авто; null — авто не показуємо */
  truckIndex: number | null;
};

const truckHtml = `
<div style="width:40px;height:40px;border-radius:50%;background:#171717;display:flex;align-items:center;justify-content:center;box-shadow:0 0 0 6px rgba(45,212,191,.35)">
  <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#2dd4bf" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M3 7h11v9H3zM14 10h4l3 3v3h-7"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>
  </svg>
</div>`;

const pointHtml = `<div style="width:16px;height:16px;border-radius:50%;background:#171717;border:3px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.3)"></div>`;

export default function TripMap({ route, fromName, toName, truckIndex }: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<LeafletMap | null>(null);
  const doneRef = useRef<Polyline | null>(null);
  const truckRef = useRef<Marker | null>(null);
  const truckIndexRef = useRef(truckIndex);
  truckIndexRef.current = truckIndex;

  // Карта створюється один раз. Leaflet працює лише в браузері, тому підвантажуємо його тут.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const L = (await import("leaflet")).default;
      if (cancelled || !boxRef.current || route.length === 0) return;
      const map = L.map(boxRef.current, { scrollWheelZoom: false, attributionControl: true });
      mapRef.current = map;
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 18,
        attribution: "© учасники OpenStreetMap",
      }).addTo(map);

      L.polyline(route, { color: "#a3a3a3", weight: 5, dashArray: "2 10", lineCap: "round" }).addTo(map);
      doneRef.current = L.polyline([], { color: "#0f766e", weight: 6, lineCap: "round", lineJoin: "round" }).addTo(map);

      const point = (latlng: LatLng, name: string, dir: "left" | "right") =>
        L.marker(latlng, { icon: L.divIcon({ html: pointHtml, className: "", iconSize: [16, 16], iconAnchor: [8, 8] }), keyboard: false })
          .bindTooltip(name, { permanent: true, direction: dir, offset: [dir === "right" ? 10 : -10, 0] })
          .addTo(map);
      const goesEast = route[route.length - 1][1] > route[0][1];
      point(route[0], fromName, goesEast ? "left" : "right");
      point(route[route.length - 1], toName, goesEast ? "right" : "left");

      truckRef.current = L.marker(route[0], {
        icon: L.divIcon({ html: truckHtml, className: "", iconSize: [40, 40], iconAnchor: [20, 20] }),
        title: "Авто",
        keyboard: false,
        zIndexOffset: 1000,
      });

      map.fitBounds(L.latLngBounds(route), { padding: [48, 48] });
      placeTruck(truckIndexRef.current);
    })();
    return () => {
      cancelled = true;
      mapRef.current?.remove();
      mapRef.current = null;
    };
    // Маршрут не змінюється, поки сторінка відкрита
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function placeTruck(index: number | null) {
    const map = mapRef.current;
    if (!map || !truckRef.current || !doneRef.current) return;
    if (index === null) {
      truckRef.current.remove();
      doneRef.current.setLatLngs([]);
      return;
    }
    const i = Math.max(0, Math.min(index, route.length - 1));
    doneRef.current.setLatLngs(route.slice(0, i + 1));
    truckRef.current.setLatLng(route[i]);
    if (!map.hasLayer(truckRef.current)) truckRef.current.addTo(map);
  }

  // Рух авто: щоразу, коли змінюється номер точки
  useEffect(() => {
    placeTruck(truckIndex);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [truckIndex]);

  return (
    <div
      ref={boxRef}
      role="img"
      aria-label={`Карта маршруту ${fromName} — ${toName}`}
      className="relative z-0 h-[420px] w-full overflow-hidden rounded-xl bg-neutral-200"
    />
  );
}
