"use client";

import { useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { ROLE_HINTS, useAccess } from "@/lib/session";
import type { SiteReport, SiteReportKind, TripDetail } from "@/lib/types";

/** Причини — як SiteReport.REASONS на сервері (server/trips/models.py). */
const REASONS: Record<SiteReportKind, [string, string][]> = {
  mismatch: [
    ["other_plate", "Інший номер тягача чи причепа"],
    ["other_driver", "Інший водій"],
    ["wrong_body", "Не той кузов або стан кузова"],
    ["other", "Інше"],
  ],
  loading_delay: [
    ["not_ready", "Вантаж не готовий"],
    ["other", "Інше"],
  ],
  refusal: [
    ["quality", "Якість вантажу"],
    ["documents", "Документи"],
    ["no_space", "Немає місця"],
    ["other", "Інше"],
  ],
};

const TITLES: Record<SiteReportKind, string> = {
  mismatch: "Машина не відповідає ТТН",
  loading_delay: "Затримка відвантаження",
  refusal: "Відмовити в прийманні",
};

const HINTS: Record<SiteReportKind, string> = {
  mismatch: "Скарга піде перевізнику, замовнику й оператору платформи. Перевізник побачить суть, але не те, хто повідомив.",
  loading_delay: "Перевізник і замовник отримають сповіщення. Простій машини з цього моменту — з вини відправника.",
  refusal: "Рейс не скасовується: замовник і перевізник вирішать, що далі — чекати, переадресувати чи повернути вантаж.",
};

/** Які кнопки доступні складу саме зараз (ті самі правила, що на сервері: trips/services.py). */
export function siteKinds(t: TripDetail): SiteReportKind[] {
  const roles = new Set(t.my_roles);
  const atLoading = roles.has("shipper") && ["planned", "loading"].includes(t.status);
  const atUnloading = roles.has("consignee") && ["in_transit", "unloading"].includes(t.status);
  const out: SiteReportKind[] = [];
  if (atLoading || atUnloading) out.push("mismatch");
  if (atLoading) out.push("loading_delay");
  if (roles.has("consignee") && t.status === "unloading") out.push("refusal");
  return out;
}

function ReportForm({ t, kind, onDone, onCancel }: { t: TripDetail; kind: SiteReportKind; onDone: () => void; onCancel: () => void }) {
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [readyAt, setReadyAt] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const photoInput = useRef<HTMLInputElement>(null);
  const needsPhoto = kind !== "loading_delay";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const body = new FormData();
    body.append("kind", kind);
    body.append("reason", reason);
    body.append("note", note);
    if (readyAt) body.append("ready_at", readyAt);
    if (photo) body.append("photo", photo);
    setBusy(true);
    setError(null);
    try {
      await api(`trips/${t.id}/site-report`, { method: "POST", body });
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="flex flex-col gap-2 border-t border-line pt-3" onSubmit={submit}>
      <div className={`text-[12px] font-semibold ${kind === "refusal" ? "text-red-800" : ""}`}>{TITLES[kind]}</div>
      <label className="flex flex-col gap-0.5">
        <span className="label">Причина</span>
        <select className="field" required value={reason} onChange={(e) => setReason(e.target.value)}>
          <option value="">— оберіть —</option>
          {REASONS[kind].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      {kind === "loading_delay" && (
        <label className="flex flex-col gap-0.5">
          <span className="label">Вантаж буде готовий</span>
          <input type="datetime-local" className="field" required value={readyAt} onChange={(e) => setReadyAt(e.target.value)} />
        </label>
      )}
      <label className="flex flex-col gap-0.5">
        <span className="label">Опис{reason === "other" ? "" : " (за потреби)"}</span>
        <textarea
          className="field h-14 py-1"
          required={reason === "other"}
          minLength={reason === "other" ? 5 : undefined}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder={kind === "refusal" ? "Напр. вологість 16 % при нормі 15 %, протокол лабораторії №…" : "Що саме не так"}
        />
      </label>
      {needsPhoto && (
        <div className="flex flex-col gap-0.5">
          <span className="label">Фото (обов’язково)</span>
          <button type="button" className="btn-secondary justify-center" onClick={() => photoInput.current?.click()}>
            {photo ? `Фото додано ✓ ${photo.name}` : "Додати фото"}
          </button>
          <input ref={photoInput} type="file" accept="image/*" capture="environment" className="hidden" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
        </div>
      )}
      <p className="text-[11px] text-quiet">{HINTS[kind]}</p>
      {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button className="btn justify-center" disabled={busy || (needsPhoto && !photo)}>Надіслати</button>
        <button type="button" className="btn-secondary justify-center" onClick={onCancel}>Скасувати</button>
      </div>
    </form>
  );
}

/** Кнопки складу на своїй точці: невідповідна машина, затримка відвантаження, відмова в прийманні. */
export function SiteReportButtons({ t, onDone }: { t: TripDetail; onDone: () => void }) {
  const { canWrite, writeHint: blockedHint, can } = useAccess();
  const [open, setOpen] = useState<SiteReportKind | null>(null);
  const kinds = siteKinds(t);
  if (kinds.length === 0) return null;
  const hint = blockedHint ?? (can("trips") ? null : ROLE_HINTS.trips);
  if (!canWrite || hint) return null;
  if (open) {
    return <ReportForm t={t} kind={open} onDone={() => { setOpen(null); onDone(); }} onCancel={() => setOpen(null)} />;
  }
  return (
    <div className="flex flex-col gap-2 border-t border-line pt-3">
      {kinds.map((k) => (
        <button key={k} className={`btn-secondary w-full justify-center ${k === "refusal" ? "text-red-800" : ""}`} onClick={() => setOpen(k)}>
          {TITLES[k]}
        </button>
      ))}
    </div>
  );
}

/** Список повідомлень складів у картці рейсу (сервер уже прибрав те, що цьому учасникові не видно). */
export function SiteReportList({ items }: { items: SiteReport[] }) {
  if (items.length === 0) return null;
  return (
    <section className={`sheet ${items.some((r) => r.kind === "refusal") ? "border-red-300" : "border-amber-300"}`}>
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Повідомлення складів</h2>
      <ul className="flex flex-col divide-y divide-line">
        {items.map((r) => (
          <li key={r.id} className="flex flex-col gap-0.5 py-2 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">{r.kind_display}</span>
              <span className="text-[12px] text-quiet">{r.where}</span>
              <span className="ml-auto text-[12px] text-quiet">{fmtDateTime(r.created_at)}</span>
            </div>
            <div>{r.reason_display}{r.ready_at && ` · готовність ${fmtDateTime(r.ready_at)}`}</div>
            {r.note && <div className="whitespace-pre-line text-[12px]">{r.note}</div>}
            <div className="text-[12px] text-quiet">
              {r.author ? `Повідомив: ${r.author.role_display.toLowerCase()}, ${r.author.company.title}` : "Автора не показуємо"}
              {r.reviewed_at && ` · розглянуто оператором ${fmtDateTime(r.reviewed_at)}`}
            </div>
            {r.has_photo && (
              <a href={`/api/site-reports/${r.id}/photo/`} target="_blank" rel="noreferrer" className="text-[12px] text-teal underline">
                фото
              </a>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
