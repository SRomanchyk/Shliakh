import type { Metadata } from "next";
import { Suspense } from "react";
import PublicOrderShareView from "@/views/PublicOrderShareView";

// Посилання на замовлення для знайомих перевізників: сторінка без входу, дані — у браузері за кодом посилання.
export const instant = false;

export const metadata: Metadata = {
  title: "Замовлення на перевезення — Шлях",
  robots: { index: false, follow: false },
};

export default function Page() {
  return (
    <Suspense fallback={<main className="p-4 text-quiet">Завантаження…</main>}>
      <PublicOrderShareView />
    </Suspense>
  );
}
