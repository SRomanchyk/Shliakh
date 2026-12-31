"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import TtnForm from "@/components/TtnForm";
import { Loading } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { TripDetail } from "@/lib/types";

/** Пакетний друк ТТН з реєстру (хвиля 5): кілька форм № 1-ТН підряд, кожна — з нового аркуша.
 *  Адреса: /cabinet/ttn/print?ids=1,2,3 (до 50 ТТН). Чужі ТТН сервер не віддає — їх пропускаємо. */
export default function TtnBatchPrintView() {
  const [trips, setTrips] = useState<TripDetail[] | null>(null);
  const [skipped, setSkipped] = useState(0);
  const [error, setError] = useState<{ message: string } | null>(null);

  useEffect(() => {
    const ids = (new URLSearchParams(window.location.search).get("ids") ?? "")
      .split(",").map((x) => Number(x)).filter((x) => Number.isInteger(x) && x > 0).slice(0, 50);
    let alive = true;
    Promise.allSettled(ids.map((id) => api<TripDetail>(`trips/${id}`))).then((results) => {
      if (!alive) return;
      const ok = results.flatMap((r) => (r.status === "fulfilled" ? [r.value] : []));
      const failed = results.find((r) => r.status === "rejected");
      if (!ok.length && failed) {
        const reason = (failed as PromiseRejectedResult).reason;
        setError({ message: reason instanceof ApiError ? reason.message : "Немає зв’язку із сервером." });
      }
      setSkipped(results.length - ok.length);
      setTrips(ok);
    });
    return () => {
      alive = false;
    };
  }, []);

  if (!trips) return <Loading error={error} loading={!error} />;
  return (
    <div className="bg-page pb-8 print:bg-white print:pb-0">
      <div className="control-panel print:hidden">
        <Link href="/cabinet/ttn">← Реєстр ТТН</Link>
        <span className="text-[12px] text-quiet">
          ТТН: {trips.length}{skipped > 0 && ` (не вдалося відкрити: ${skipped})`}. Щоб отримати PDF: «Друк» → «Зберегти як PDF».
        </span>
        <button className="btn ml-auto" disabled={!trips.length} onClick={() => window.print()}>Друк / PDF</button>
      </div>
      {error && <p role="alert" className="p-4 text-red-700">{error.message}</p>}
      {!trips.length && !error && <p className="p-4 text-quiet">Не вибрано жодної ТТН.</p>}
      {trips.map((t, i) => (
        <article key={t.id}
          className={`doc mx-auto mt-4 max-w-[210mm] bg-white px-12 py-10 text-[12px] leading-snug text-black shadow print:mt-0 print:max-w-none print:p-0 print:shadow-none ${i < trips.length - 1 ? "break-after-page" : ""}`}>
          <TtnForm t={t} />
        </article>
      ))}
    </div>
  );
}
