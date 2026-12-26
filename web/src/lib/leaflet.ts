"use client";

/* Карта Leaflet з OpenStreetMap: бібліотеку беремо з CDN (як в адмінці), без встановлення пакетів. */

const VERSION = "1.9.4";
const CSS = `https://unpkg.com/leaflet@${VERSION}/dist/leaflet.css`;
const JS = `https://unpkg.com/leaflet@${VERSION}/dist/leaflet.js`;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type L = any;

let loading: Promise<L> | null = null;

export function loadLeaflet(): Promise<L> {
  const w = window as unknown as { L?: L };
  if (w.L) return Promise.resolve(w.L);
  if (loading) return loading;
  loading = new Promise((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = CSS;
    document.head.appendChild(link);
    const script = document.createElement("script");
    script.src = JS;
    script.async = true;
    script.onload = () => resolve(w.L);
    script.onerror = () => {
      loading = null;
      reject(new Error("Не вдалося завантажити карту. Перевірте інтернет."));
    };
    document.head.appendChild(script);
  });
  return loading;
}
