"use client";

import { useState } from "react";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useAccess } from "@/lib/session";
import type { TripDetail, TripShare } from "@/lib/types";

const SHARERS = ["customer", "shipper", "consignee"] as const;
const VISIBLE = ["loading", "in_transit", "unloading"];
// Після доставки чи скасування посилання ще діє 3 дні — показуємо його й кнопку «Відкликати»
const CLOSED = ["delivered", "cancelled", "dispute"];

function isSharer(t: TripDetail): boolean {
  return t.my_roles.some((r) => (SHARERS as readonly string[]).includes(r));
}

/** Чи показувати «Поділитися трекінгом»: стороні угоди (не перевізнику), поки машину видно на карті. */
export function canShareTracking(t: TripDetail): boolean {
  return VISIBLE.includes(t.status) && isSharer(t);
}

/** «Поділитися трекінгом» (П-6): посилання без входу для стороннього складу чи диспетчера.
 *  Посилання можна відкликати; само гасне через 3 дні після доставки. */
export default function ShareTracking({ t }: { t: TripDetail }) {
  const relevant = isSharer(t) && (VISIBLE.includes(t.status) || CLOSED.includes(t.status));
  const { data, reload } = useApi<TripShare>(relevant ? `trips/${t.id}/share` : null);
  const [state, setState] = useState<TripShare | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const { canWrite, can } = useAccess();

  const share = state ?? data;
  if (!relevant || !canWrite || !can("trips") || !share) return null;
  if (!share.path && !share.can_share) return null;
  const url = share.path ? `${window.location.origin}${share.path}` : null;

  async function run(method: "POST" | "DELETE") {
    setBusy(true);
    setError(null);
    try {
      setState(await api<TripShare>(`trips/${t.id}/share`, { method }));
      setConfirm(false);
      reload();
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
          <p className="text-[12px] text-quiet">
            {share.expires_at
              ? `Посилання діє до ${fmtDateTime(share.expires_at)} — 3 дні після завершення рейсу.`
              : "Посилання діє до 3 днів після доставки. Можна відкликати будь-коли."}
          </p>
          <div className="flex flex-wrap gap-2">
            <button className="btn" onClick={copy}>{copied ? "Скопійовано ✓" : "Копіювати"}</button>
            <a className="btn-secondary" href={url} target="_blank" rel="noreferrer">Відкрити</a>
            {share.can_revoke && !confirm && (
              <button className="btn-secondary" disabled={busy} onClick={() => setConfirm(true)}>Відкликати посилання</button>
            )}
          </div>
          {confirm && (
            <div role="alertdialog" className="rounded border border-amber-200 bg-amber-50 p-2 text-[12px]">
              <p className="mb-2">Посилання перестане відкриватися в усіх, кому ви його надіслали. Потім можна створити нове.</p>
              <div className="flex gap-2">
                <button className="btn" disabled={busy} onClick={() => run("DELETE")}>
                  {busy ? "Відкликаємо…" : "Так, відкликати"}
                </button>
                <button className="btn-secondary" disabled={busy} onClick={() => setConfirm(false)}>Скасувати</button>
              </div>
            </div>
          )}
        </div>
      ) : (
        <button className="btn-secondary" disabled={busy} onClick={() => run("POST")}>
          {busy ? "Створюємо…" : "Поділитися трекінгом"}
        </button>
      )}
      {error && <p role="alert" className="mt-2 text-[12px] text-red-700">{error}</p>}
    </section>
  );
}
