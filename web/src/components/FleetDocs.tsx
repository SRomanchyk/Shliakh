"use client";

import { useRef, useState } from "react";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useAccess } from "@/lib/session";
import type { FleetComplaint, FleetDocReview, FleetDocStatus, FleetSubjectKind, TripFleetDocs } from "@/lib/types";

/** Документи ТЗ (рішення 28.12.2026): замовник, відправник і одержувач бачать лише результат перевірки;
 * скани — тільки перевізник і оператор. Скарга йде оператору; перевізник бачить суть і фото (рішення 29.12.2026,
 * хвиля 2: автора у формі попереджаємо, що за фото його можуть упізнати), але не назву автора. */

const TONE: Record<FleetDocStatus["status"], string> = {
  checked: "bg-emerald-100 text-emerald-900",
  not_checked: "bg-neutral-200 text-neutral-700",
  remarks: "bg-amber-100 text-amber-900",
  blocked: "bg-red-100 text-red-800",
};

export function DocStatusBadge({ s }: { s: FleetDocStatus }) {
  return <span className={`badge ${TONE[s.status]}`}>{s.label}</span>;
}

function errorText(e: unknown) {
  return e instanceof ApiError ? e.message : "Немає зв’язку із сервером.";
}

function ComplaintItem({ c, onDone }: { c: FleetComplaint; onDone: () => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function reply(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`fleet-complaints/${c.id}/reply`, { method: "POST", body: { text } });
      setText("");
      onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="flex flex-col gap-0.5 py-2 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{c.subject_label}</span>
        <span className={`badge ${c.is_active ? "bg-amber-100 text-amber-900" : "bg-neutral-200 text-neutral-700"}`}>{c.state_display}</span>
        <span className="ml-auto text-[12px] text-quiet">{fmtDateTime(c.created_at)}</span>
      </div>
      <div>{c.reason_display}{c.trip && <span className="text-[12px] text-quiet"> · ТТН {c.trip.ttn_number}</span>}</div>
      {c.note && <div className="whitespace-pre-line text-[12px]">{c.note}</div>}
      <div className="text-[12px] text-quiet">
        {c.author ? `Ваша скарга (${c.author.role_display.toLowerCase()})` : "Автора не показуємо"}
      </div>
      {c.has_photo && (
        <a href={`/api/fleet-complaints/${c.id}/photo/`} target="_blank" rel="noreferrer" className="text-[12px] text-teal underline">фото до скарги</a>
      )}
      {c.carrier_reply && <div className="text-[12px]"><span className="label">Відповідь перевізника: </span>{c.carrier_reply}</div>}
      {c.decided_at && (
        <div className="text-[12px]">
          <span className="label">Рішення оператора {fmtDateTime(c.decided_at)}: </span>{c.state_display.toLowerCase()}
          {c.decision_note && ` — ${c.decision_note}`}
        </div>
      )}
      {c.can_reply && (
        <form className="mt-1 flex flex-col gap-1" onSubmit={reply}>
          <textarea className="field h-14 py-1" required minLength={5} value={text} onChange={(e) => setText(e.target.value)}
            placeholder="Що виправлено (новий скан, дані) або чому документи правильні" />
          {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
          <button className="btn-secondary self-start" disabled={busy}>Відповісти оператору</button>
        </form>
      )}
    </li>
  );
}

function ComplaintForm({ tripId, data, onDone, onCancel }: { tripId: number; data: TripFleetDocs; onDone: () => void; onCancel: () => void }) {
  const [subject, setSubject] = useState<FleetSubjectKind>(data.subjects[0]?.subject ?? "tractor");
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const photoInput = useRef<HTMLInputElement>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const body = new FormData();
    body.append("subject", subject);
    body.append("reason", reason);
    body.append("note", note);
    if (photo) body.append("photo", photo);
    setBusy(true);
    setError(null);
    try {
      await api(`trips/${tripId}/fleet-complaint`, { method: "POST", body });
      onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="flex flex-col gap-2 border-t border-line pt-3" onSubmit={submit}>
      <div className="text-[12px] font-semibold">Повідомити про невідповідність документів</div>
      <label className="flex flex-col gap-0.5">
        <span className="label">Чого стосується</span>
        <select className="field" value={subject} onChange={(e) => setSubject(e.target.value as FleetSubjectKind)}>
          {data.subjects.map((s) => <option key={s.subject} value={s.subject}>{s.label}</option>)}
        </select>
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Причина</span>
        <select className="field" required value={reason} onChange={(e) => setReason(e.target.value)}>
          <option value="">— оберіть —</option>
          {data.reasons.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
        </select>
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Опис{reason === "other" ? "" : " (за потреби)"}</span>
        <textarea className="field h-14 py-1" required={reason === "other"} minLength={reason === "other" ? 5 : undefined}
          value={note} onChange={(e) => setNote(e.target.value)} placeholder="Що саме не збігається" />
      </label>
      <div className="flex flex-col gap-0.5">
        <span className="label">Фото (за бажанням)</span>
        <button type="button" className="btn-secondary justify-center" onClick={() => photoInput.current?.click()}>
          {photo ? `Фото додано ✓ ${photo.name}` : "Додати фото"}
        </button>
        <input ref={photoInput} type="file" accept="image/*" capture="environment" className="hidden" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
        <p className={`text-[11px] ${photo ? "rounded border border-amber-300 bg-amber-50 p-1.5 text-amber-900" : "text-quiet"}`}>
          Фото побачить і перевізник. За ним вас можуть упізнати: ваш склад, ворота, люди чи машини в кадрі, час зйомки.
          Знімайте лише документ чи номер машини.
        </p>
      </div>
      <p className="text-[11px] text-quiet">
        Скарга піде оператору платформи. Перевізник побачить суть{photo ? " і фото" : ""} і зможе відповісти, але назви
        вашої компанії не побачить. Рішення ухвалює оператор.
      </p>
      {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button className="btn justify-center" disabled={busy}>Надіслати</button>
        <button type="button" className="btn-secondary justify-center" onClick={onCancel}>Скасувати</button>
      </div>
    </form>
  );
}

/** Картка рейсу: результат перевірки документів машини й водія, кнопка скарги й скарги, які видно мені. */
export function TripFleetDocsCard({ tripId }: { tripId: number }) {
  const { data, reload } = useApi<TripFleetDocs>(`trips/${tripId}/fleet-docs`);
  const { canWrite } = useAccess();
  const [open, setOpen] = useState(false);
  if (!data || data.subjects.length === 0) return null;
  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Документи машини й водія</h2>
      <ul className="flex flex-col gap-1">
        {data.subjects.map((s) => (
          <li key={s.subject} className="flex flex-wrap items-center justify-between gap-2">
            <span>{s.label}</span>
            <DocStatusBadge s={s.status} />
          </li>
        ))}
      </ul>
      <p className="mt-1 text-[11px] text-quiet">Скани документів бачать лише перевізник і оператор платформи.</p>
      {data.complaints.length > 0 && (
        <ul className="mt-2 flex flex-col divide-y divide-line border-t border-line pt-2">
          {data.complaints.map((c) => <ComplaintItem key={c.id} c={c} onDone={reload} />)}
        </ul>
      )}
      {data.can_complain && canWrite && (open ? (
        <ComplaintForm tripId={tripId} data={data} onDone={() => { setOpen(false); reload(); }} onCancel={() => setOpen(false)} />
      ) : (
        <button className="btn-secondary mt-2 w-full justify-center" onClick={() => setOpen(true)}>Повідомити про невідповідність</button>
      ))}
    </section>
  );
}

/** «Автопарк»: позначка біля запису — що потребує дій перевізника. */
export function DocReviewNote({ r }: { r?: FleetDocReview }) {
  if (!r) return null;
  const show = r.status === "blocked" || r.flags.length > 0 || r.open_complaints > 0;
  return (
    <div className="mt-0.5 flex min-w-48 flex-col gap-0.5 whitespace-normal text-[12px] font-normal">
      <span><DocStatusBadge s={r} /></span>
      {show && r.blocked_reason && <span className="text-red-800">{r.blocked_reason}</span>}
      {r.flags.map((f) => (
        <span key={f.code} className={f.level === "problem" ? "text-red-800" : "text-amber-800"} title={f.label}>{f.text}</span>
      ))}
      {r.open_complaints > 0 && <span className="text-amber-800">Скарг на розгляді: {r.open_complaints}</span>}
    </div>
  );
}

/** «Автопарк»: скарги на документи — суть без автора, відповідь оператору. */
export function FleetComplaintsPanel({ items, onDone }: { items: FleetComplaint[]; onDone: () => void }) {
  if (items.length === 0) return null;
  const active = items.filter((c) => c.is_active).length;
  return (
    <section className={`sheet m-3 sm:m-4 ${active ? "border-amber-300" : ""}`}>
      <h2 className="mb-2 text-[13px] font-semibold text-plum">
        Скарги на документи{active ? ` — на розгляді: ${active}` : ""}
      </h2>
      <p className="mb-2 text-[12px] text-quiet">
        Учасники рейсів повідомили про невідповідність. Перевірте документ, за потреби виправте його в записі й відповідайте
        оператору — рішення ухвалює він. Хто повідомив, не показуємо.
      </p>
      <ul className="flex flex-col divide-y divide-line">
        {items.map((c) => <ComplaintItem key={c.id} c={c} onDone={onDone} />)}
      </ul>
    </section>
  );
}
