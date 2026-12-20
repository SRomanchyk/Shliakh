// Дії водія. Кожна змінює рейс у пам’яті прототипу, тож кабінет замовника бачить зміни одразу.

import type { DriverStage, Trip, TripEvent } from "@/data/demo";
import { updateTrip } from "@/lib/demoStore";

function clock(d = new Date()): string {
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function dateTime(d = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getDate())}.${p(d.getMonth() + 1)}, ${clock(d)}`;
}

function withEvent(trip: Trip, text: string, kind: TripEvent["kind"] = "info"): TripEvent[] {
  return [{ time: clock(), text, kind }, ...(trip.events ?? [])];
}

/** Етап водія. Якщо водій ще нічого не натискав, береться зі статусу рейсу */
export function stageOf(trip: Trip): DriverStage | null {
  if (trip.driverStage) return trip.driverStage;
  if (trip.status === "Завантаження") return "to-loading";
  if (trip.status === "В дорозі") return "to-unloading";
  if (trip.status === "Доставлено") return "done";
  return null;
}

export function arrived(trip: Trip) {
  const stage = stageOf(trip);
  if (stage === "to-loading") {
    updateTrip(trip.id, { driverStage: "at-loading", events: withEvent(trip, `Водій прибув на завантаження, ${trip.from}`) });
  } else if (stage === "to-unloading") {
    updateTrip(trip.id, { driverStage: "at-unloading", events: withEvent(trip, `Водій прибув на вивантаження, ${trip.to}`) });
  }
}

export function ticketPhoto(trip: Trip) {
  const stage = stageOf(trip);
  if (stage === "at-loading") {
    updateTrip(trip.id, { ticketLoading: true, events: withEvent(trip, "Фото талону зважування на завантаженні додано") });
  } else if (stage === "at-unloading") {
    updateTrip(trip.id, { ticketUnloading: true, events: withEvent(trip, "Фото талону зважування на вивантаженні додано") });
  }
}

export function loadedOrUnloaded(trip: Trip) {
  const stage = stageOf(trip);
  if (stage === "at-loading") {
    updateTrip(trip.id, {
      status: "В дорозі",
      driverStage: "to-unloading",
      arrivalNote: "ETA",
      simStart: 0,
      events: withEvent(trip, "Завантажено, е-ТТН підписано водієм. Авто виїхало"),
    });
  } else if (stage === "at-unloading") {
    updateTrip(trip.id, {
      status: "Доставлено",
      driverStage: "done",
      arrival: dateTime(),
      arrivalNote: "прибув",
      events: withEvent(trip, "Вивантажено, отримувач підписав е-ТТН"),
    });
  }
}

export function reportDelay(trip: Trip, reason: string, minutes: number) {
  updateTrip(trip.id, {
    delayMin: (trip.delayMin ?? 0) + minutes,
    events: withEvent(trip, `Затримка ${minutes} хв: ${reason.toLowerCase()}`, "warn"),
  });
}
