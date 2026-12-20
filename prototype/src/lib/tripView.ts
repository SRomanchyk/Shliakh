// Розрахунки для картки рейсу: демо-маршрут, етапи з часом, документи.

import { cities, type Trip, type TripStatus } from "@/data/demo";

export type LatLng = [number, number];

/** Демо-маршрут: 60 точок між містами з легким вигином, щоб лінія скидалась на дорогу */
export function demoRoute(trip: Trip): LatLng[] {
  const a = cities.find((c) => c.name === trip.from);
  const b = cities.find((c) => c.name === trip.to);
  if (!a || !b) return [];
  const n = 60;
  const dLat = b.lat - a.lat;
  const dLng = b.lng - a.lng;
  const len = Math.hypot(dLat, dLng) || 1;
  // Перпендикуляр до прямої лінії: на нього зсуваємо точки
  const pLat = -dLng / len;
  const pLng = dLat / len;
  const seed = Number(trip.id) % 2 === 0 ? 1 : -1;
  return Array.from({ length: n + 1 }, (_, i) => {
    const t = i / n;
    const bend = seed * len * (0.12 * Math.sin(Math.PI * t) + 0.02 * Math.sin(5 * Math.PI * t));
    return [a.lat + dLat * t + pLat * bend, a.lng + dLng * t + pLng * bend];
  });
}

/** Кольори позначок статусу — однакові в таблиці й на картці рейсу */
export const statusChipClass: Record<TripStatus, string> = {
  "Очікує пропозицій": "bg-sky-100 text-sky-900",
  "Підпис договору": "bg-amber-100 text-amber-900",
  "Завантаження": "bg-orange-100 text-orange-900",
  "В дорозі": "bg-teal-100 text-teal-900",
  "Доставлено": "bg-neutral-200 text-neutral-800",
};

const ORDER: TripStatus[] = ["Очікує пропозицій", "Підпис договору", "Завантаження", "В дорозі", "Доставлено"];

export function statusRank(s: TripStatus): number {
  return ORDER.indexOf(s);
}

/** Чи видно авто на карті: лише після підписання договору */
export function trackingOpen(s: TripStatus): boolean {
  return statusRank(s) >= statusRank("Завантаження");
}

/** «20.12, 16:40» → дата 2026 року */
function parseArrival(arrival: string): Date {
  const m = arrival.match(/(\d{2})\.(\d{2}),\s*(\d{2}):(\d{2})/);
  if (!m) return new Date(2026, 11, 20, 12, 0);
  return new Date(2026, Number(m[2]) - 1, Number(m[1]), Number(m[3]), Number(m[4]));
}

function fmt(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getDate())}.${p(d.getMonth() + 1)}, ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export type Step = { label: string; time: string | null; state: "done" | "current" | "todo" };

/** Етапи рейсу. Час вигаданий: відраховується від часу прибуття і довжини маршруту */
export function tripSteps(trip: Trip): Step[] {
  const arrive = parseArrival(trip.arrival);
  const travelH = trip.distanceKm / 60;
  const at = (hoursBeforeArrival: number) => fmt(new Date(arrive.getTime() - hoursBeforeArrival * 3600_000));
  const rank = statusRank(trip.status);
  const steps: { label: string; doneFrom: number; hours: number }[] = [
    { label: "Заявку опубліковано", doneFrom: 0, hours: travelH + 30 },
    { label: "Перевізника обрано", doneFrom: 1, hours: travelH + 28 },
    { label: "Договір-заявку підписано КЕП", doneFrom: 2, hours: travelH + 24 },
    { label: "Оплату зарезервовано", doneFrom: 2, hours: travelH + 23.5 },
    { label: "Завантажено, е-ТТН підписано водієм", doneFrom: 3, hours: travelH + 0.5 },
    { label: "Вивантажено, отримувач підписав е-ТТН", doneFrom: 4, hours: 0 },
  ];
  let currentGiven = false;
  return steps.map((s) => {
    if (rank >= s.doneFrom) return { label: s.label, time: at(s.hours), state: "done" as const };
    if (!currentGiven) {
      currentGiven = true;
      return { label: s.label, time: null, state: "current" as const };
    }
    return { label: s.label, time: null, state: "todo" as const };
  });
}

export type DocRow = { name: string; status: string; tone: "gray" | "wait" | "ok" };

export function tripDocuments(s: TripStatus): DocRow[] {
  const r = statusRank(s);
  return [
    r < 1
      ? { name: "Договір-заявка", status: "Ще не сформовано", tone: "gray" }
      : r === 1
        ? { name: "Договір-заявка", status: "Підписав перевізник, чекає на вас", tone: "wait" }
        : { name: "Договір-заявка", status: "Підписано обома сторонами", tone: "ok" },
    r < 2
      ? { name: "Рахунок на фрахт", status: "—", tone: "gray" }
      : r < 4
        ? { name: "Рахунок на фрахт", status: "Виставлено, оплату зарезервовано", tone: "wait" }
        : { name: "Рахунок на фрахт", status: "Оплачено перевізнику", tone: "ok" },
    r < 2
      ? { name: "Е-ТТН", status: "—", tone: "gray" }
      : r === 2
        ? { name: "Е-ТТН", status: "Формується", tone: "wait" }
        : r === 3
          ? { name: "Е-ТТН", status: "Підписали відправник і водій", tone: "wait" }
          : { name: "Е-ТТН", status: "Підписано всіма", tone: "ok" },
    r < 4
      ? { name: "Акт виконаних робіт", status: "—", tone: "gray" }
      : { name: "Акт виконаних робіт", status: "Підписано обома сторонами", tone: "ok" },
  ];
}
