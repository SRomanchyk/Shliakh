// Пам'ять прототипу: рейси, створені під час показу, зберігаються в браузері (localStorage).
// Бекенду й бази немає. «Скинути демо» повертає початкові дані з src/data/demo.ts.

import { useMemo, useSyncExternalStore } from "react";
import { trips as demoTrips, type Trip } from "@/data/demo";

const KEY = "shliakh-demo-v1";

type DemoState = { created: Trip[]; lastCreatedId: string | null };

const EMPTY: DemoState = { created: [], lastCreatedId: null };

let cachedRaw: string | null = null;
let cachedState: DemoState = EMPTY;
const listeners = new Set<() => void>();

function read(): DemoState {
  const raw = window.localStorage.getItem(KEY);
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    try {
      cachedState = raw ? { ...EMPTY, ...JSON.parse(raw) } : EMPTY;
    } catch {
      cachedState = EMPTY;
    }
  }
  return cachedState;
}

function write(state: DemoState) {
  window.localStorage.setItem(KEY, JSON.stringify(state));
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  // Зміни з іншої вкладки браузера (знадобиться для екрана водія)
  const onStorage = (e: StorageEvent) => {
    if (e.key === KEY) listener();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function useDemoState(): DemoState {
  return useSyncExternalStore(subscribe, read, () => EMPTY);
}

/** Усі рейси: щойно створені зверху, далі демонстраційні */
export function useAllTrips(): Trip[] {
  const { created } = useDemoState();
  return useMemo(() => [...created, ...demoTrips], [created]);
}

export function nextTripId(): string {
  const all = [...read().created, ...demoTrips];
  return String(Math.max(...all.map((t) => Number(t.id))) + 1);
}

export function addTrip(trip: Trip) {
  const s = read();
  write({ created: [trip, ...s.created], lastCreatedId: trip.id });
}

export function clearLastCreated() {
  write({ ...read(), lastCreatedId: null });
}

export function resetDemo() {
  window.localStorage.removeItem(KEY);
  listeners.forEach((l) => l());
}
