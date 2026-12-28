"use client";

/* Карта Leaflet з OpenStreetMap: бібліотеку беремо з CDN (як в адмінці), без встановлення пакетів. */

const VERSION = "1.9.4";
const CSS = `https://unpkg.com/leaflet@${VERSION}/dist/leaflet.css`;
const JS = `https://unpkg.com/leaflet@${VERSION}/dist/leaflet.js`;
/* Перевірка цілісності (SRI): браузер не виконає файл, якщо CDN віддасть щось інше, ніж офіційний реліз.
   Хеші — для версії 1.9.4 (leafletjs.com/download.html; звірено з файлами unpkg 28.12.2026).
   Змінюєте VERSION — оновіть і хеші, інакше карта не завантажиться. */
const CSS_SRI = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=";
const JS_SRI = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=";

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
    link.integrity = CSS_SRI;
    link.crossOrigin = "anonymous";
    document.head.appendChild(link);
    const script = document.createElement("script");
    script.src = JS;
    script.integrity = JS_SRI;
    script.crossOrigin = "anonymous";
    script.async = true;
    script.onload = () => resolve(w.L);
    script.onerror = () => {
      loading = null;
      reject(new Error("Не вдалося завантажити карту. Перевірте інтернет або оновіть сторінку."));
    };
    document.head.appendChild(script);
  });
  return loading;
}
