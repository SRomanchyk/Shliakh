import { Suspense } from "react";
import DriverView from "@/views/DriverView";

// Дані водія завантажуються в браузері за особистим посиланням.
export const instant = false;

export default function Page() {
  return (
    <Suspense fallback={<main className="p-4 text-quiet">Завантаження…</main>}>
      <DriverView />
    </Suspense>
  );
}
