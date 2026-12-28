import type { Metadata } from "next";
import { Suspense } from "react";
import PublicTrackingView from "@/views/PublicTrackingView";

// П-6: сторінка за посиланням без входу; дані завантажуються в браузері й оновлюються щохвилини.
export const instant = false;

export const metadata: Metadata = {
  title: "Трекінг рейсу — Шлях",
  robots: { index: false, follow: false },
};

export default function Page() {
  return (
    <Suspense fallback={<main className="p-4 text-quiet">Завантаження…</main>}>
      <PublicTrackingView />
    </Suspense>
  );
}
