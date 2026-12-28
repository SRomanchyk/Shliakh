"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { useAccess } from "@/lib/session";
import type { TripDetail, TripShare } from "@/lib/types";

const SHARERS = ["customer", "shipper", "consignee"] as const;
const VISIBLE = ["loading", "in_transit", "unloading"];

/** Чи показувати «Поділитися трекінгом»: стороні угоди (не перевізнику), поки машину видно на карті. */
export function canShareTracking(t: TripDetail): boolean {
  return VISIBLE.includes(t.status) && t.my_roles.some((r) => (SHARERS as readonly string[]).includes(r));
}

/** «Поділитися трекінгом» (П-6): посилання без входу для стороннього складу чи диспетчера. */
export default function ShareTracking({ t }: { t: TripDetail }) {
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const { canWrite, can } = useAccess();

  if (!canShareTracking(t) || !canWrite || !can("trips")) return null;

  async function share() {
    setBusy(true);
    setError(null);
    try {
      const r = await api<TripShare>(`trips/${t.id}/share`, { method: "POST" });
      if (r.path) setUrl(`${window.location.origin}${r.path}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Не вдалося скопіювати: виділіть посилання й скопіюйте вручну.");
    }
  }

  return (
    <section className="sheet">
      <h2 className="mb-1 text-[13px] font-semibold text-plum">Поділитися трекінгом</h2>
      <p className="mb-2 text-[12px] text-quiet">
        Посилання для складу чи диспетчера без реєстрації: машина на карті, час прибуття й статус. Телефону водія там немає.
      </p>
      {url ? (
        <div className="flex flex-col gap-2">
          <input
            className="field text-[12px]"
            readOnly
            value={url}
            onFocus={(e) => e.currentTarget.select()}
            aria-label="Посилання на трекінг"
          />
          <div className="flex gap-2">
            <button className="btn" onClick={copy}>{copied ? "Скопійовано ✓" : "Копіювати"}</button>
            <a className="btn-secondary" href={url} target="_blank" rel="noreferrer">Відкрити</a>
          </div>
        </div>
      ) : (
        <button className="btn-secondary" disabled={busy} onClick={share}>
          {busy ? "Створюємо…" : "Поділитися трекінгом"}
        </button>
      )}
      {error && <p role="alert" className="mt-2 text-[12px] text-red-700">{error}</p>}
    </section>
  );
}
